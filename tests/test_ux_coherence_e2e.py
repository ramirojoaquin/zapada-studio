"""Coherencia de la interfaz (paquete E): atajos y paleta con nombres parejos, chips que explican por qué están
bloqueados (Dedos, Mi voz) y el indicador "Ped." del teclado en pantalla. Clics reales sobre la vista de obra."""
from __future__ import annotations

import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID
from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.keyboard import KeyboardWidget
from zapada.app.viewers.song_viewer_options import COLLAPSES_LAST_PROPERTY
from zapada.app.viewers.viewer_catalog import VOICE_VIEWER
from zapada.app.work.work_view import WorkView
from zapada.audio.midi_io import PedalEvent
from zapada.works.view_state import NOTES_MODES, NOTES_OWN


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def view(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    work_view = WorkView(JobQueue(), settings)
    qtbot.addWidget(work_view)
    work_view.resize(1500, 900)
    work_view.show()
    return work_view


def test_practice_shortcuts_have_consistent_names():
    expected = {
        "toggle_click": ("Metronome: on or off", "Shift+K"),
        "cycle_count_in": ("Count-in: none, 1 or 2 bars", "Ctrl+Shift+K"),
        "toggle_take_recording": ("Record a take: start or stop", "Ctrl+R"),
        "add_annotation": ("Add an annotation here", "Ctrl+Shift+M"),
        "toggle_fingering": ("Fingers on the piano: on or off", None),
    }
    for action_id, (label, key) in expected.items():
        spec = SHORTCUTS_BY_ID[action_id]
        assert spec.label == label
        if key:
            assert key in spec.keys[0]
    seen: list[str] = []
    for spec in SHORTCUTS:
        if not seen or seen[-1] != spec.menu:
            assert spec.menu not in seen, f"El grupo {spec.menu} aparece partido"
            seen.append(spec.menu)
    assert "Practice" in seen


def test_fingers_blocked_without_hands_explains_why(view):
    toolbar = view.stage.roll_toolbar
    toolbar.set_has_hands(False)
    chip = toolbar.fingering_check
    assert not chip.isEnabled() and toolbar.is_fingering_blocked
    assert "no hand" in chip.toolTip()
    toolbar.set_has_hands(True)
    assert chip.isEnabled() and "no hand" not in chip.toolTip()


def test_my_voice_in_scroll_explains_and_with_one_click_goes_back_to_bars(view):
    options = view.stage.voice_options
    button = options.my_voice_button
    view.stage.notes_modes.choose(VOICE_VIEWER, NOTES_MODES[0])
    assert options.is_my_voice_blocked and not button.isChecked()
    assert "over the bars" in button.toolTip()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert view.stage.notes_modes.mode(VOICE_VIEWER) == NOTES_OWN
    assert not options.is_my_voice_blocked and button.isChecked()


def test_my_voice_is_the_last_chip_to_turn_icon_only(view):
    assert view.stage.voice_options.my_voice_button.property(COLLAPSES_LAST_PROPERTY) is True


def test_ped_shows_on_the_keyboard_only_with_the_pedal_pressed():
    QApplication.instance() or QApplication([])
    widget = KeyboardWidget()
    widget.resize(1040, 100)
    widget.set_geometry_mode("full")
    widget.set_notes(HandNoteIndex([]))
    before = render_scene(widget)
    widget.set_live_pedal(True)
    assert widget.is_live_pedal_down
    assert render_scene(widget) != before
    widget.set_live_pedal(False)
    assert render_scene(widget) == before


def test_the_midi_keyboard_pedal_reaches_the_keyboards_of_the_work(view):
    view.midi.pedal_changed.emit(PedalEvent(127))
    assert all(widget.is_live_pedal_down for widget in view.stage.note_keyboards())
    view.midi.pedal_changed.emit(PedalEvent(0))
    assert not any(widget.is_live_pedal_down for widget in view.stage.note_keyboards())


def test_ped_turns_off_when_the_port_is_lost_or_wait_mode_ends(view):
    def keyboards_lit() -> list[bool]:
        return [widget.is_live_pedal_down for widget in view.stage.note_keyboards()]

    view.midi.pedal_changed.emit(PedalEvent(127))
    assert all(keyboards_lit())
    view.midi.status_changed.emit()  # sin puerto de entrada abierto
    assert not any(keyboards_lit())
    view.midi.pedal_changed.emit(PedalEvent(127))
    view.wait_session.state_changed.emit()  # el modo de espera no está prendido
    assert not any(keyboards_lit())
