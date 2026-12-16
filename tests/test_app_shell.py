"""New interface: settings, command palette, language, sidebar, stage and transport."""
import pytest
from gpu_raster import video_stand_in
from PySide6.QtCore import QCoreApplication, QSettings

from zapada.app.dialogs.command_palette import matches, score
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, tooltip_for
from zapada.audio.playback_clock import PlaybackClock


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def new_settings(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def test_default_settings_follow_the_system_language(tmp_path):
    settings = new_settings(tmp_path)
    assert settings.language == "system"
    assert settings.default_source == "auto"
    assert settings.fullscreen_keyboard == "floating"


def test_settings_reject_invalid_values_and_remember_the_work(tmp_path):
    settings = new_settings(tmp_path)
    settings.language = "xx"
    settings.default_lookahead = 99
    assert settings.language == "system"
    assert settings.default_lookahead <= 12
    work = tmp_path / "work"
    settings.set_work_state(work, 42.5, 80)
    assert settings.work_position(work) == pytest.approx(42.5)
    assert settings.work_speed(work) == 80


def test_palette_searches_by_subsequence_and_prioritizes_the_start():
    assert matches("tsp", "Toggle spectrogram")
    assert not matches("xyz", "Play / pause")
    assert score("play", "Play / pause") < score("play", "Speed 100% display")


def test_shortcuts_are_unique_and_tooltips_show_the_key():
    keys = [key for spec in SHORTCUTS for key in spec.keys]
    assert len(keys) == len(set(keys))
    assert tooltip_for(SHORTCUTS_BY_ID["toggle_fullscreen"]).endswith("(F11)")


def test_spanish_translation_is_complete(qapp):
    assert install_language("es")
    try:
        assert QCoreApplication.translate("Shortcuts", "Play / pause") == "Reproducir / pausar"
        help_text = QCoreApplication.translate("Visualization", "Wheel: seek. Ctrl+wheel: change how much of the "
                                               "future is visible. Drag: scrub. Click: select a note. Shift+click: "
                                               "add or remove. Ctrl+drag: select a box. Right click: change hand.")
        assert help_text.startswith("Rueda")
    finally:
        install_language("en")
    assert QCoreApplication.translate("Shortcuts", "Play / pause") == "Play / pause"


def test_sidebar_collapses_and_switches_panel(qtbot):
    from PySide6.QtWidgets import QLabel

    from zapada.app.work.sidebar import Sidebar
    bar = Sidebar()
    qtbot.addWidget(bar)
    bar.add_page("markers", "ph.bookmarks", "Markers", QLabel("a"))
    bar.add_page("loops", "ph.repeat", "Loops", QLabel("b"))
    bar.show_page("loops")
    assert bar.current_page() == "loops"
    bar.set_collapsed(True, is_animated=False)
    assert bar.is_collapsed()
    bar.toggle()
    assert not bar.is_collapsed()


def test_stage_orders_the_parts_according_to_the_view(qtbot):
    from zapada.app.work.stage import Stage
    stage = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage)
    pieces = stage._piano_widgets
    splitter = stage.piano_splitter
    assert [splitter.indexOf(pieces[name]) for name in ("keyboard", "roll")] == [0, 1]
    stage.set_roll_mode("falling")
    assert [splitter.indexOf(pieces[name]) for name in ("keyboard", "roll")] == [1, 0]
    assert stage.shown_viewers() == ("piano",) and not stage.is_viewer_shown("staff")
    assert stage.roll_controls.view_mode.button("scroll") is not None
    stage.set_fullscreen(True, "hidden")
    assert not stage.is_part_shown("roll") and not stage.is_part_shown("keyboard")
    stage.set_fullscreen(True, "below")
    assert stage.is_part_shown("keyboard")


def test_transport_shows_transposition_and_loop(qtbot):
    from zapada.app.player.transport import TransportBar, format_transpose
    bar = TransportBar(PlaybackClock())
    qtbot.addWidget(bar)
    assert format_transpose(2) == "+2" and format_transpose(-3) == "-3" and format_transpose(0) == "0"
    bar.set_loop(1.0, None)
    assert bar.loop_a_button.isChecked() and not bar.loop_b_button.isChecked()
    bar.set_loop(None, None)
    assert not bar.loop_clear_button.isEnabled()


def test_piano_roll_colors_by_hand_and_otherwise_uses_the_layer_color():
    import numpy as np
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor

    from zapada.app.ui import theme
    from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN, VisibleNotes
    from zapada.app.viewers.roll_lane import UNKNOWN_VELOCITY_ALPHA, build_roll_notes
    layer = QColor("#af95df")
    visible = VisibleNotes(np.array([1.0, 1.0, 1.0, 2.0]), np.array([2.0, 2.0, 2.0, 2.5]), np.array([60, 62, 64, 65]),
                            np.array([127, 127, 127, 0]))
    hands = np.array([HAND_RIGHT, HAND_LEFT, HAND_UNKNOWN, HAND_UNKNOWN])
    plot = QRectF(62, 18, 800, 440)
    rects, colors = build_roll_notes(visible, hands, layer, plot, 0.0, 100.0, 5.0)
    rgb = lambda color: [color.redF(), color.greenF(), color.blueF()]
    assert np.allclose(colors[0, :3], rgb(theme.RIGHT_HAND)) and np.allclose(colors[1, :3], rgb(theme.LEFT_HAND))
    assert np.allclose(colors[2, :3], rgb(layer)) and colors[2, 3] == 1.0
    assert np.isclose(colors[3, 3], UNKNOWN_VELOCITY_ALPHA / 255)
    assert np.allclose(rects[0], [62 + 100, 18 + (108 - 60) * 5 + 0.5, 99, 4])
    without_hands, _ = build_roll_notes(visible, None, layer, plot, 0.0, 100.0, 5.0)
    assert np.allclose(without_hands, rects)


def test_empty_markers_panel_shows_a_centered_state_and_a_main_button(qtbot):
    from PySide6.QtWidgets import QPushButton

    from zapada.app.work.panels import MarkersPanel
    panel = MarkersPanel()
    qtbot.addWidget(panel)
    add = next(button for button in panel.findChildren(QPushButton) if button.text() == "Add here")
    assert add.property("variant") == "primary" and not add.icon().isNull()


def test_overlaid_keyboard_draws_no_resting_keys(qtbot):
    from gpu_raster import render_scene
    from PySide6.QtCore import QSize

    from zapada.app.viewers.piano.keyboard import KeyboardWidget
    keyboard = KeyboardWidget()
    qtbot.addWidget(keyboard)
    keyboard.resize(QSize(880, 100))
    keyboard.set_style("overlay")
    image = render_scene(keyboard)
    quarter_note = keyboard.key_geometry().key(61)
    assert image.pixelColor(int(quarter_note.center), 30).alpha() == 0
    assert image.pixelColor(int(keyboard.key_geometry().key(60).center), 90).alpha() == 0


def test_the_timeline_repaints_only_if_the_playhead_changes_pixel(qtbot, monkeypatch):
    from zapada.app.player.timeline import TimelineWidget
    from zapada.audio.playback_clock import PlaybackClock

    clock = PlaybackClock(duration=1000.0)
    timeline = TimelineWidget(clock)
    qtbot.addWidget(timeline)
    timeline.resize(500, 40)
    timeline.grab()
    updates: list[int] = []
    monkeypatch.setattr(timeline, "update", lambda: updates.append(1))
    clock.jump(0.01)
    timeline.refresh_playhead()
    assert updates == []
    clock.jump(500.0)
    timeline.refresh_playhead()
    assert updates == [1]


def test_the_video_closes_with_its_button(qtbot):
    from zapada.app.work.stage import Stage
    stage = Stage(video_stand_in(), PlaybackClock())
    panel = stage.work_splitter
    panel.addWidget(stage)
    qtbot.addWidget(panel)
    panel.show()
    stage.set_parts_visible({"video": True})
    stage.video_frame.show_corner_button()
    assert stage.video_frame.close_button.isVisible()
    with qtbot.waitSignal(stage.close_requested) as signal:
        stage.video_frame.close_button.click()
    assert signal.args == ["video"]
    stage.set_fullscreen(True, "below")
    assert not stage.video_frame.close_button.isVisible()


def test_the_close_buttons_hide_the_panel_and_sync_the_shortcut(qtbot):
    from zapada.app.main_window import MainWindow
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    vista = window.work_view
    for part in ("video",):
        assert vista.checked_state(f"toggle_{part}") is False
        vista.stage.set_parts_visible({part: True})
        assert vista.checked_state(f"toggle_{part}") is True
        with qtbot.waitSignal(vista.state_changed):
            vista.stage.close_requested.emit(part)
        assert not vista.stage.visible_parts[part]
        assert vista.checked_state(f"toggle_{part}") is False
        assert not window.actions_by_id[f"toggle_{part}"].isChecked()

    bar = vista.sidebar
    assert not bar.is_collapsed()
    bar.close_button.click()
    assert bar.is_collapsed()
    assert vista.checked_state("toggle_sidebar") is False

    window.jobs_dock.show()
    assert window.actions_by_id["toggle_jobs"].isChecked()
    window.jobs_dock.titleBarWidget().findChild(type(bar.close_button)).click()
    assert window.jobs_dock.isHidden()
    assert not window.actions_by_id["toggle_jobs"].isChecked()
