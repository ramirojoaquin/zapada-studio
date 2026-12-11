"""Floating keyboard in full screen, inline speed and the full screen button of the video."""
import pytest
from gpu_raster import video_stand_in
from PySide6.QtCore import QPointF, QSettings

from zapada.app.settings import AppSettings
from zapada.app.viewers.piano.floating_keyboard import (
    MIN_HEIGHT,
    MIN_WIDTH,
    SNAP_DISTANCE,
    PanelRect,
    clamp_rect,
    default_rect,
    denormalize_rect,
    normalize_rect,
    resize_rect,
    snap_rect,
)
from zapada.audio.playback_clock import PlaybackClock


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def test_default_position_is_centered_above_the_keyboard_of_the_video():
    rect = default_rect(2000, 1100, keyboard_top=800)
    assert rect.width == pytest.approx(1200)
    assert rect.x + rect.width / 2 == pytest.approx(1000)
    assert rect.bottom < 800


def test_the_panel_stays_inside_the_screen_with_a_minimum_size():
    rect = clamp_rect(PanelRect(-500, 5000, 10, 10), 1920, 1080)
    assert rect.width == MIN_WIDTH and rect.height >= MIN_HEIGHT
    assert rect.x == 0 and rect.bottom == pytest.approx(1080)
    panel_height = clamp_rect(PanelRect(100, 100, 600, 590), 1920, 1080)
    assert panel_height.height <= 600 * 0.5


def test_the_panel_reaches_from_edge_to_edge_of_the_screen():
    full_rect = clamp_rect(PanelRect(-30, 200, 5000, 150), 1920, 1080)
    assert (full_rect.x, full_rect.width, full_rect.right) == (0, 1920, 1920)
    panel_height = clamp_rect(PanelRect(0, 0, 1920, 5000), 1920, 1080)
    assert panel_height.height == pytest.approx(1920 * 0.5) and panel_height.bottom <= 1080


def test_soft_snapping_to_edges_and_center():
    snapped = snap_rect(PanelRect(9, 300, 400, 80), 1920, 1080)
    assert snapped.x == 0
    right_edge = snap_rect(PanelRect(1920 - 400 - 5, 300, 400, 80), 1920, 1080)
    assert right_edge.right == 1920
    centered = snap_rect(PanelRect((1920 - 400) / 2 + 7, 300, 400, 80), 1920, 1080)
    assert centered.x == pytest.approx((1920 - 400) / 2)
    free = snap_rect(PanelRect(300, 300, 400, 80), 1920, 1080)
    assert free.x == 300 and free.y == 300


def test_normalized_geometry_round_trip():
    rect = PanelRect(400, 200, 800, 120)
    values = normalize_rect(rect, 2000, 1000)
    assert values == pytest.approx((0.2, 0.2, 0.4, 0.12))
    round_trip = denormalize_rect(values, 2000, 1000)
    assert (round_trip.x, round_trip.y, round_trip.width, round_trip.height) == pytest.approx((400, 200, 800, 120))


def test_resizing_does_not_flip_the_panel():
    rect = PanelRect(100, 100, 600, 100)
    wider = resize_rect(rect, "r", QPointF(50, 0), 1920, 1080)
    assert wider.width == 650 and wider.x == 100
    squeezed = resize_rect(rect, "lt", QPointF(10000, 10000), 1920, 1080)
    assert squeezed.width == MIN_WIDTH and squeezed.height == MIN_HEIGHT


def test_resizing_reaches_the_edges_and_snaps_to_them():
    rect = PanelRect(100, 100, 600, 100)
    left_edge = resize_rect(rect, "l", QPointF(-100 + SNAP_DISTANCE - 1, 0), 1920, 1080)
    assert left_edge.x == 0 and left_edge.right == 700
    right_edge = resize_rect(rect, "r", QPointF(1220 - SNAP_DISTANCE + 1, 0), 1920, 1080)
    assert right_edge.right == 1920
    outside = resize_rect(rect, "lr", QPointF(-5000, 0), 1920, 1080)
    assert outside.x == 0 and outside.width >= MIN_WIDTH
    filled = resize_rect(PanelRect(0, 100, 600, 100), "r", QPointF(9000, 0), 1920, 1080)
    assert (filled.x, filled.width) == (0, 1920)
    below = resize_rect(rect, "b", QPointF(0, 9000), 1920, 1080)
    assert below.bottom == 1080


def test_settings_keep_the_geometry_of_the_floating_keyboard(tmp_path):
    app_settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    assert app_settings.floating_keyboard_geometry is None
    assert app_settings.fullscreen_keyboard == "floating"
    app_settings.floating_keyboard_geometry = (0.1, 0.2, 0.6, 0.1)
    assert app_settings.floating_keyboard_geometry == pytest.approx((0.1, 0.2, 0.6, 0.1))
    app_settings.floating_keyboard_geometry = None
    assert app_settings.floating_keyboard_geometry is None
    app_settings.fullscreen_keyboard = "floating"
    assert app_settings.fullscreen_keyboard == "floating"


def test_inline_speed_goes_back_to_100_and_follows_the_steps(qtbot):
    from zapada.app.ui.controls import SpeedControl
    control = SpeedControl()
    qtbot.addWidget(control)
    requests = []
    control.speed_requested.connect(requests.append)
    control.set_speed(80)
    assert control.value_button.text() == "80%"
    control.value_button.click()
    control.plus_button.click()
    control.minus_button.click()
    control.slider.setValue(72)
    assert requests == [100, 85, 75, 70]
    assert control.speed() == 70
    control.set_speed(150)
    assert not control.plus_button.isEnabled() and control.minus_button.isEnabled()


def test_the_transport_compacts_on_narrow_screens(qtbot):
    from zapada.app.player.transport import TransportBar
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.resize(2400, 64)
    transport_bar.show()
    qtbot.waitExposed(transport_bar)
    assert transport_bar.compact_level == 0
    transport_bar.resize(900, 64)
    qtbot.wait(10)
    assert transport_bar.compact_level > 0
    assert transport_bar.controls_row.minimumSize().width() <= 900 or transport_bar.compact_level == 3


def test_the_transport_compacts_when_a_label_grows_without_a_width_change(qtbot):
    """The loop text grows the row without a resize of the bar: it still compacts and nothing overlaps."""
    from zapada.app.player.transport import TransportBar
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.resize(2400, 64)
    transport_bar.show()
    qtbot.waitExposed(transport_bar)
    qtbot.wait(50)
    margins = transport_bar.layout().contentsMargins()
    transport_bar.resize(transport_bar._row_minimum_width() + margins.left() + margins.right() + 20, 64)
    qtbot.waitUntil(lambda: transport_bar.width() < 2400)
    assert transport_bar.compact_level == 0
    transport_bar.set_loop(30.0, 38.0)
    available = transport_bar.width() - margins.left() - margins.right()
    qtbot.waitUntil(lambda: transport_bar.compact_level > 0, timeout=2000)
    assert transport_bar._row_minimum_width() <= available
    assert transport_bar.time_label.geometry().right() < transport_bar.speed_control.geometry().left()


def test_the_floating_keyboard_only_in_separate_full_screen(qtbot):
    from zapada.app.work.stage import Stage
    stage_widget = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage_widget)
    assert stage_widget.floating_keyboard.isHidden()
    stage_widget.set_fullscreen(True, "floating")
    assert not stage_widget.floating_keyboard.isHidden()
    assert stage_widget.floating_keyboard.keyboard in stage_widget.note_keyboards()
    stage_widget.set_fullscreen(True, "overlay")
    assert stage_widget.floating_keyboard.isHidden()
    stage_widget.set_fullscreen(False, "floating")
    assert stage_widget.floating_keyboard.isHidden()


def test_the_full_screen_button_appears_on_mouse_over(qtbot):
    from zapada.app.work.stage import Stage
    stage_widget = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage_widget)
    stage_widget.show()
    qtbot.waitExposed(stage_widget)
    frame = stage_widget.video_frame
    frame.show_corner_button()
    assert frame.corner_button.isVisible() and frame.corner_timer.isActive()
    assert frame.corner_timer.interval() == 2500


def test_the_header_of_the_floating_panel_always_in_sight(qtbot):
    from zapada.app.work.stage import Stage
    stage_widget = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage_widget)
    stage_widget.resize(1200, 700)
    stage_widget.show()
    qtbot.waitExposed(stage_widget)
    stage_widget.set_fullscreen(True, "floating")
    panel = stage_widget.floating_keyboard
    assert not panel.is_hovered
    assert panel.reset_button.isVisible() and panel.close_button.isVisible()


def test_the_keyboard_control_in_the_bar_has_a_label_and_does_not_compact(qtbot):
    from zapada.app.player.transport import COMPACT_LEVELS, TransportBar
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.set_overlay(True)
    transport_bar.set_keyboard_placement("floating")
    assert "Piano" in transport_bar.keyboard_button.text()
    for level in range(COMPACT_LEVELS):
        transport_bar.apply_compact_level(level)
        assert not transport_bar.keyboard_button.isHidden()


def _escenario_pantalla_completa(qtbot, ancho=1920, panel_height=1080):
    from zapada.app.work.stage import Stage
    stage_widget = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(stage_widget)
    stage_widget.resize(ancho, panel_height)
    stage_widget.show()
    qtbot.waitExposed(stage_widget)
    stage_widget.set_fullscreen(True, "floating")
    return stage_widget


def test_the_keys_of_the_panel_reach_from_edge_to_edge_and_to_the_bottom(qtbot):
    stage_widget = _escenario_pantalla_completa(qtbot)
    panel = stage_widget.floating_keyboard
    panel.set_panel_rect(PanelRect(0.0, 100.0, float(stage_widget.video_frame.width()), 140.0))
    keyboard_widget = panel.keyboard.geometry()
    assert keyboard_widget.x() == 0 and keyboard_widget.width() == panel.width()
    assert keyboard_widget.bottom() == panel.height() - 1


def test_the_transport_at_1920_in_full_screen_shows_the_full_speed_and_chip(qtbot, dark_theme):
    from zapada.app.player.transport import TransportBar
    from zapada.app.work.video_frame import TRANSPORT_OVERLAY_MARGIN
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.set_keyboard_placement("floating")
    transport_bar.set_overlay(True)
    transport_bar.resize(1920 - 2 * TRANSPORT_OVERLAY_MARGIN, 90)
    transport_bar.show()
    qtbot.waitExposed(transport_bar)
    # With the style sheet of the app, a Full HD screen only drops the small captions: the 5 s jumps, the speed
    # slider and the labels of the practice tools stay.
    assert transport_bar.compact_level <= 1
    assert transport_bar.back_button.isVisible() and transport_bar.forward_button.isVisible()
    assert transport_bar.speed_control.slider.isVisible() and transport_bar.speed_control.minus_button.isVisible()
    assert transport_bar.speed_control.plus_button.isVisible() and transport_bar.keyboard_button.isVisible()
    assert transport_bar.keyboard_button.width() >= transport_bar.keyboard_button.sizeHint().width()


def test_the_transport_in_full_screen_never_hides_the_speed_slider(qtbot):
    from zapada.app.player.transport import COMPACT_LEVELS, TransportBar
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.set_overlay(True)
    for level in range(COMPACT_LEVELS):
        transport_bar.apply_compact_level(level)
        assert not transport_bar.speed_control.slider.isHidden()
    transport_bar.set_overlay(False)
    transport_bar.apply_compact_level(COMPACT_LEVELS - 1)
    assert transport_bar.speed_control.slider.isHidden()


def test_the_transport_recomputes_its_compaction_when_the_chip_label_changes(qtbot):
    from zapada.app.player.transport import TransportBar
    transport_bar = TransportBar(PlaybackClock())
    qtbot.addWidget(transport_bar)
    transport_bar.set_overlay(True)
    transport_bar.set_keyboard_placement("hidden")
    transport_bar.show()
    transport_bar.resize(1240, 90)
    qtbot.waitExposed(transport_bar)
    transport_bar.set_keyboard_placement("overlay")
    assert transport_bar.controls_row.minimumSize().width() <= 1240 - 2 * 4 or transport_bar.compact_level == 5
    level = transport_bar.compact_level
    transport_bar.compact_level_for(transport_bar.width())
    assert transport_bar.compact_level == level
