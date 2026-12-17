"""Curated Others tracks end to end: the main window with the real player (mpv with ao=null) and the
mixer in its process with the null output (conftest.py), over a band work with a curation.json like the one of
a band work (tests/curated_work.py).

With real clicks: the units of Others at the top level, M, S and volume of a unit, fold and unfold Woodwinds,
recover the discarded viola and listen to it in the mixer, answer the question of the doubtful one, confirm what was
found, return to Others what was folded into Guitar, choose a unit as my part, and check that everything stays saved
in work.json and in curation.json when the work is reopened."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_mix_integration_e2e import TONES, assert_saved, open_band_work, open_tracks_panel, play
from test_mix_ui_e2e import click, drag_slider, right_click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.ui.data_names import unit_name
from zapada.app.viewers.viewer_catalog import native_viewer
from zapada.audio.mix_state import MixState, PartMode
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

WORK_ID = "band-curated"
SECONDS = 20.0
UNITS = ("other/woodwind", "other/clarinet", "other/saxophone", "other/organ", "other/accordion")


@pytest.fixture
def curated_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    write_curation(paths, SECONDS)
    return paths.root


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def controller(window):
    return window.work_view.controller


def panel(window):
    return window.work_view.mix.panel


def rows(window):
    return panel(window).rows


def lane(window, track: str):
    """The lane header: M, S and volume of the tracks with a lane live there, not in the panel row."""
    return window.work_view.multitrack.view.headers[track]


def gains(window) -> dict[str, float]:
    return controller(window)._source_gains()


def choose_menu_action(qtbot, window, track: str, text: str) -> None:
    """Opens the row menu with one click and chooses the action with another, like a person."""
    click(rows(window)[track].options_button)
    menu = panel(window).options_menu
    qtbot.waitUntil(menu.isVisible, timeout=2000)
    action = next(action for action in menu.actions() if action.text() == text)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(action).center())


def wait_for_level(qtbot, window, track: str) -> None:
    qtbot.waitUntil(lambda: rows(window)[track].volume.meter.level > 0, timeout=5000)


def test_curated_units_live_in_the_mixer_and_the_decisions_survive_reopening(qtbot, window, curated_work):
    root = curated_work
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    assert set(UNITS) <= set(rows(window))
    # Other is never a row: its units stand at the top level and Woodwinds comes unfolded.
    assert "other" not in rows(window)
    assert rows(window)["guitar"].detail_label.text() == "+1.1 dB from the background mix"
    assert all(rows(window)[unit].isVisible() for unit in UNITS)
    assert rows(window)["other/organ"].name_label.text() == "Organ"
    assert rows(window)["other/organ"].detail_label.text() == "Not confirmed"
    play(qtbot, window)

    # M of a unit: Others sounds minus the sax.
    click(lane(window, "other/saxophone").mute_button)
    assert controller(window).mix_state().tracks["other/saxophone"].is_muted
    assert gains(window)["other"] == 1.0 and gains(window)["other/saxophone"] == -1.0
    qtbot.waitUntil(lambda: controller(window).is_mix_sounding, timeout=5000)

    # S of a unit: only it sounds and its meter (and the one of its family) moves.
    click(lane(window, "other/clarinet").solo_button)
    assert gains(window)["other/clarinet"] == 1.0 and gains(window)["other"] == 0.0
    wait_for_level(qtbot, window, "other/clarinet")
    wait_for_level(qtbot, window, "other/woodwind")
    right_click(lane(window, "other/clarinet").solo_button)
    assert not controller(window).mix_state().tracks.get("other/clarinet", MixState().settings("x")).is_soloed

    # Volume of a unit.
    drag_slider(lane(window, "other/organ").volume.slider, 40)
    volume = controller(window).mix_state().tracks["other/organ"].volume_percent
    assert abs(volume - 40) <= 2 and gains(window)["other/organ"] == pytest.approx(volume / 100 - 1.0)

    # The Woodwinds arrow only folds or unfolds its rows: the sound and the saved state do not change.
    before = controller(window).mix_state()
    click(rows(window)["other/woodwind"].expand_button)
    assert not rows(window)["other/saxophone"].isVisible() and gains(window)["other/saxophone"] == -1.0
    assert controller(window).mix_state() == before
    click(rows(window)["other/woodwind"].expand_button)
    assert rows(window)["other/saxophone"].isVisible() and gains(window)["other/saxophone"] == -1.0
    state = assert_saved(qtbot, window, root)
    assert state == before

    # the discarded viola is recovered from the tracks view and heard in the mixer.
    section = panel(window).curation_section
    click(section.discarded_toggle)
    assert not section.discarded_rows["other/bells"].recover_button.isEnabled()
    click(section.discarded_rows["other/viola"].recover_button)
    assert [(item["key"], item["action"]) for item in read_decisions(root)] == [("other/viola", "recover")]
    assert "other/viola" in rows(window) and "other/viola" not in section.discarded_rows
    assert "other/viola" in section.cards
    assert rows(window)["other/viola"].detail_label.text() == "Doubtful: see below"
    click(lane(window, "other/viola").solo_button)
    assert gains(window)["other/viola"] == 1.0
    wait_for_level(qtbot, window, "other/viola")
    click(lane(window, "other/viola").solo_button)

    # the question of the doubtful one is answered in the panel; the unit takes that name and its profile.
    click(section.cards["other/accordion"].buttons["Bandoneon"])
    assert rows(window)["other/accordion"].name_label.text() == "Bandoneon"
    assert "other/accordion" not in section.cards
    answer = next(item for item in read_decisions(root) if item["action"] == "answer")
    assert answer["choice"] == "Bandoneon" and answer["instrument"] == "bandoneon"

    # confirming what was found removes the notice.
    choose_menu_action(qtbot, window, "other/organ", "Confirm: it is Organ")
    assert rows(window)["other/organ"].detail_label.text() == ""

    # Return to Others the electric guitar folded into Guitar.
    choose_menu_action(qtbot, window, "guitar", "Return Electric guitar to the background mix")
    assert rows(window)["guitar"].detail_label.text() == ""
    assert "other/electric-guitar" not in gains(window)

    # Play along on a unit, with the instrument it suggests.
    popover = window.work_view.mix.popover
    click(window.work_view.mix.control.part_button)
    click(popover.track_carets["other/woodwind"])
    click(popover.option("track:other/clarinet"))
    popover.hide()
    click(window.work_view.mix.control.switch)
    state = controller(window).mix_state()
    assert state.your_part.track == "other/clarinet" and state.your_part.instrument == "clarinet-bb"
    assert state.is_your_part_enabled and state.your_part.mode == PartMode.MUTED
    assert window.work_view.mix.control.part_button.text() == "Clarinet: muted"
    assert rows(window)["other/clarinet"].detail_label.text() == "Muted: you play it"
    assert gains(window)["other/clarinet"] == -1.0 and gains(window)["other/woodwind"] == 0.0
    state = assert_saved(qtbot, window, root)

    # On reopening, the mixer state and the decisions on the curation are still there.
    window.show_library()
    open_band_work(qtbot, window, root)
    assert controller(window).mix_state() == state
    open_tracks_panel(window)
    assert rows(window)["other/accordion"].name_label.text() == "Bandoneon"
    assert rows(window)["other/viola"].isVisible() and rows(window)["other/organ"].detail_label.text() == ""
    assert rows(window)["other/saxophone"].isVisible() and lane(window, "other/saxophone").mute_button.isChecked()
    assert lane(window, "other/organ").volume.slider.value() == state.tracks["other/organ"].volume_percent
    assert window.work_view.mix.control.part_button.text() == "Clarinet: muted"
    assert {item["action"] for item in read_decisions(root)} == {"recover", "answer", "confirm", "unfold"}
    assert WorkPaths(root).curation_file.is_file()


def test_a_keyboards_head_the_classifier_hears_as_a_bandoneon_asks_and_becomes_bandoneon(qtbot, window, curated_work):
    """The unit of the Keyboards head (key other/keys) that the curation named after the Accordion head, because the
    classifier hears neither Keyboards nor Accordion there, is a question; answering Bandoneon names the track and
    gives it the bandoneon's profile and viewer."""
    paths = WorkPaths(curated_work)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    for unit in payload["units"]:
        if unit["key"] == "other/accordion":
            unit.update(key="other/keys", aliases=["other/accordion"])
    payload["questions"] = [unit for unit in payload["units"] if unit["doubtful"]]
    payload["discarded"] = [entry for entry in payload["discarded"] if entry["key"] != "other/keys"]
    paths.curation_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    open_band_work(qtbot, window, curated_work)
    open_tracks_panel(window)
    section = panel(window).curation_section
    assert rows(window)["other/keys"].name_label.text() == "Accordion or bandoneon (doubtful)"
    click(section.cards["other/keys"].buttons["Bandoneon"])
    assert rows(window)["other/keys"].name_label.text() == "Bandoneon"
    assert "other/keys" not in section.cards
    answer = next(item for item in read_decisions(curated_work) if item["action"] == "answer")
    assert answer["key"] == "other/keys" and answer["instrument"] == "bandoneon"
    assert native_viewer(answer["instrument"]) == "bandoneon"


def test_removing_a_unit_moves_it_to_discarded_and_names_where_its_sound_stays(qtbot, window, curated_work):
    open_band_work(qtbot, window, curated_work)
    open_tracks_panel(window)
    click(lane(window, "other/saxophone").mute_button)
    # The person split Woodwinds into its 2 instruments: without the saxophone it gives way to the clarinet (R2), so
    # the saxophone's sound stays in the background mix, and the menu says so before the click.
    choose_menu_action(qtbot, window, "other/saxophone", "Remove: leave it in the background mix")
    assert "other/saxophone" not in rows(window)
    assert "other/saxophone" not in controller(window).mix_state().tracks
    assert "other/saxophone" not in gains(window) and controller(window).is_original_active()
    row = panel(window).curation_section.discarded_rows["other/saxophone"]
    assert row.detail_label.text() == "You removed it: it sounds in the background mix"
    click(panel(window).curation_section.discarded_toggle)
    click(row.recover_button)
    assert rows(window)["other/saxophone"].isVisible()
    assert [(item["key"], item["action"]) for item in read_decisions(curated_work)] == [("other/saxophone", "recover")]
    # A top-level unit stays in the background mix too, which is no track.
    choose_menu_action(qtbot, window, "other/organ", "Remove: leave it in the background mix")
    organ = panel(window).curation_section.discarded_rows["other/organ"]
    assert organ.detail_label.text() == "You removed it: it sounds in the background mix"


def test_the_lanes_of_the_units_recovered_from_others_use_unit_name_and_follow_the_language(
        qtbot, window, curated_work):
    """Each Others instrument with a lane is named as in the Tracks panel (`unit_name`), in the header and in the
    Part menu, and changes with the language without reopening the work."""
    open_band_work(qtbot, window, curated_work)
    view = window.work_view
    qtbot.waitUntil(lambda: any(track.startswith("other/") for track in view.multitrack.view.headers), timeout=15000)
    curated = controller(window).curated_tracks()
    tracks = [track for track in view.multitrack.view.headers if track.startswith("other/")]
    # A family (Woodwinds) has a lane and is a group part (it opens in its family roll), with its instruments.
    parts = {part.track for part in view.stage_slots.parts}
    assert tracks and {"other/woodwind", "other/clarinet", "other/saxophone"} <= parts
    menu = view.stage_slots.part_menu

    def assert_names() -> set[str]:
        view.stage_slots.part_menu.set_rows(view.stage_slots.part_rows(None))
        names = set()
        for track in tracks:
            expected = unit_name(curated.unit(track))
            assert lane(window, track).name_label.text() == expected, track
            if track in parts:
                assert menu.rows[track].name_label.text() == expected, track
            names.add(expected)
        return names

    english = assert_names()
    install_language("es")
    QApplication.processEvents()
    spanish = assert_names()
    assert spanish != english
