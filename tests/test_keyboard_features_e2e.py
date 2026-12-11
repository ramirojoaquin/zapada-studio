"""Light up keys (COMP-09) and Fingers (COMP-10) with real clicks: the button, the right click to the default value, the
palette action, what is saved per work and what goes out through the fake MIDI port. Captures of the three views."""
from __future__ import annotations

import os
from pathlib import Path

from gpu_raster import render_scene
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_curation_palette_e2e import run_from_palette
from test_midi_io import FakeBackend
from test_staff_pane import english, make_work, open_work, process_pool, window  # noqa: F401

from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.keyboard import KeyboardWidget
from zapada.app.viewers.piano.piano_roll import PianoRollWidget, RollLayer
from zapada.audio.midi_io import AUTO_PORT
from zapada.audio.playback_clock import PlaybackClock
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

LEFT_BUTTON = Qt.MouseButton.LeftButton
OUTPUT_PORT = "Salida:Salida 30:0"


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def saved_fingering(root: Path) -> bool:
    return read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).is_fingering_visible


def test_fingers_with_click_right_click_palette_and_saving(qtbot, window, tmp_path):
    root = make_work(tmp_path / "obra")
    open_work(qtbot, window, root)
    work_view = window.work_view
    check = work_view.fingering_check
    assert not check.isChecked()
    assert check.isVisible()

    QTest.mouseClick(check, LEFT_BUTTON)
    assert check.isChecked()
    assert work_view.falling.is_fingering_visible and work_view.roll.is_fingering_visible
    assert all(keyboard.is_fingering_visible for keyboard in work_view.stage.note_keyboards())

    right_click(check)
    assert not check.isChecked()
    assert not work_view.falling.is_fingering_visible and not work_view.roll.is_fingering_visible

    shown = run_from_palette(window, "fingers", "Fingers on the piano: on or off")
    assert "Fingers on the piano: on or off" in shown
    assert check.isChecked() and work_view.roll.is_fingering_visible

    work_view._save_view_settings()
    assert saved_fingering(root)
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    assert window.work_view.fingering_check.isChecked()
    assert window.work_view.falling.is_fingering_visible


def test_lighting_keys_with_click_right_click_and_palette(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    work_view = window.work_view
    backend = FakeBackend([], [OUTPUT_PORT])
    work_view.midi._backend_factory = lambda: backend
    work_view.midi.configure(AUTO_PORT, "Salida:Salida")
    session = work_view.wait_session
    button = work_view.wait_panel.lights_panel.switch_row.switch
    assert not button.isChecked() and not session.is_lighting
    assert backend.sent == []

    QTest.mouseClick(button, LEFT_BUTTON)
    assert button.isChecked() and session.is_lighting

    right_click(button)
    assert not button.isChecked() and not session.is_lighting

    shown = run_from_palette(window, "light the keys", "Light the keys: on or off")
    assert "Light the keys: on or off" in shown
    assert session.is_lighting and button.isChecked()
    session.set_lights_enabled(False)


def test_without_a_chosen_output_the_button_turns_on_but_nothing_plays(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    work_view = window.work_view
    backend = FakeBackend([], [OUTPUT_PORT])
    work_view.midi._backend_factory = lambda: backend
    work_view.midi.configure(AUTO_PORT, "")
    button = work_view.wait_panel.lights_panel.switch_row.switch
    QTest.mouseClick(button, LEFT_BUTTON)
    work_view.wait_session.on_tick()
    assert backend.sent == []
    assert "No MIDI output chosen" in work_view.wait_panel.lights_panel.status_label.text()
    button.setChecked(False)


def scale_notes() -> list[dict]:
    pitches = [60, 62, 64, 65, 67, 69, 71, 72]
    return [{"pitch": pitch, "start": 1.0 + 0.5 * step, "end": 1.4 + 0.5 * step, "velocity": 90, "hand": "R"}
            for step, pitch in enumerate(pitches)]


def test_screenshot_of_the_three_views_with_fingers(qtbot):
    notes = scale_notes()
    clock = PlaybackClock()
    clock.duration = 30.0
    roll = PianoRollWidget(clock)
    roll.resize(1000, 1400)
    roll.set_layers([RollLayer("audio", HandNoteIndex(notes), QColor(240, 80, 80), True)])
    clock.jump(2.5)
    falling = FallingRollWidget()
    falling.resize(1040, 400)
    falling.set_geometry_mode("full")
    falling.set_notes(HandNoteIndex(notes))
    falling.set_lookahead(4)
    falling.set_time(0.0)
    keyboard = KeyboardWidget()
    keyboard.resize(1040, 100)
    keyboard.set_geometry_mode("full")
    keyboard.set_notes(HandNoteIndex(notes))
    keyboard.set_time(1.2)
    views = {"roll": roll, "falling": falling, "keyboard": keyboard}
    without = {name: render_scene(widget) for name, widget in views.items()}
    png_dir = os.environ.get("ZAPADA_PNG_DIR")
    for name, widget in views.items():
        widget.set_fingering_visible(True)
        with_fingers = render_scene(widget)
        assert with_fingers != without[name], name
        widget.set_fingering_visible(False)
        assert render_scene(widget) == without[name], name
        if png_dir:
            widget.set_fingering_visible(True)
            render_scene(widget).save(str(Path(png_dir) / f"fingering-{name}.png"))
