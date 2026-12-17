"""The names of the multitrack headers are shown whole while the row has room, are elided with the whole name in the
tooltip when it does not, and the width of the headers' column is dragged on its handle and remembered."""
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401
from test_multitrack_view import DURATION, make_lane

from zapada.app.mixer.multitrack_view import HEADER_MAX_WIDTH, HEADER_MIN_WIDTH, HEADER_WIDTH, MultitrackView
from zapada.app.settings import AppSettings
from zapada.app.ui import theme
from zapada.audio.playback_clock import PlaybackClock

pytestmark = pytest.mark.usefixtures("process_pool")

NAMES = ["Teclados", "Bandoneón", "Contrabajo", "Violoncello"]


def named_lane(name: str):
    lane = make_lane(name.lower())
    lane.title = lambda: name
    lane.subtitle = lambda: "Bajo de 4"
    return lane


@pytest.fixture
def view(qtbot):
    theme.apply_style_sheet()
    widget = MultitrackView(PlaybackClock(DURATION))
    qtbot.addWidget(widget)
    widget.resize(1200, 700)
    widget.set_lanes([named_lane(name) for name in NAMES])
    widget.set_timeline(DURATION, np.arange(0.0, 60.0, 2.0), np.arange(1, 31))
    widget.show()
    QTest.qWaitForWindowExposed(widget)
    return widget


def is_whole(header) -> bool:
    label = header.name_label
    return label.width() >= QFontMetrics(label.font()).horizontalAdvance(label.text())


@pytest.mark.parametrize("lane_height", [30, 40, 60, 90])
def test_names_are_whole_at_the_default_width_in_every_lane_height(view, lane_height):
    view.set_lane_height(lane_height)
    QApplication.processEvents()
    for header in view.headers.values():
        assert is_whole(header), (header.name_label.text(), header.name_label.width())


def test_names_are_whole_in_the_strip(view):
    for header in view.headers.values():
        header.set_layout_mode(20, True)
    QApplication.processEvents()
    for header in view.headers.values():
        assert is_whole(header)


def test_a_narrow_column_elides_the_name_and_the_tooltip_has_it_whole(view):
    view.set_lane_height(30)
    view.set_header_width(HEADER_MIN_WIDTH)
    QApplication.processEvents()
    narrowest = view.header_column_holder.minimumWidth()
    assert view.header_width() == narrowest < HEADER_WIDTH + 100
    header = view.headers["bandoneón"]
    assert not is_whole(header)
    assert "Bandoneón" in header.name_label.toolTip()


def drag_handle(view, delta: int) -> None:
    handle = view.header_splitter.handle(1)
    start = QPoint(handle.width() // 2, handle.height() // 2)
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(handle, start + QPoint(delta, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(delta, 0))
    QApplication.processEvents()


def test_dragging_the_handle_changes_the_width_and_reports_it(view, qtbot):
    before = view.header_width()
    with qtbot.waitSignal(view.header_width_changed) as changed:
        drag_handle(view, 60)
    assert view.header_width() == before + 60
    assert changed.args == [before + 60]


def test_the_width_stops_at_its_limits(view):
    drag_handle(view, 500)
    assert view.header_width() == HEADER_MAX_WIDTH
    drag_handle(view, -(HEADER_MAX_WIDTH - 20))
    assert view.header_width() == view.header_column_holder.minimumWidth() >= HEADER_MIN_WIDTH


def test_a_double_click_on_the_handle_goes_back_to_the_width_that_fits(view, qtbot):
    fitted = view.header_width()
    drag_handle(view, 80)
    handle = view.header_splitter.handle(1)
    with qtbot.waitSignal(view.header_width_changed) as changed:
        QTest.mouseDClick(handle, Qt.MouseButton.LeftButton)
    assert changed.args == [0]
    assert view.header_width() == fitted
    assert fitted >= HEADER_WIDTH


def test_the_width_survives_the_settings_and_a_new_view(view, qtbot, tmp_path):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings = AppSettings(store)
    view.header_width_changed.connect(lambda width: setattr(settings, "multitrack_header_width", width))
    drag_handle(view, 50)
    chosen = view.header_width()
    store.sync()
    reopened = MultitrackView(PlaybackClock(DURATION))
    qtbot.addWidget(reopened)
    reopened.resize(1200, 700)
    reopened.set_header_width(AppSettings(QSettings(str(tmp_path / "settings.ini"),
                                                    QSettings.Format.IniFormat)).multitrack_header_width)
    reopened.set_lanes([named_lane(name) for name in NAMES])
    reopened.show()
    QTest.qWaitForWindowExposed(reopened)
    assert reopened.header_width() == chosen




def test_the_width_comes_back_when_the_work_is_reopened_and_in_a_new_window(qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    multitrack_view = window.work_view.multitrack.view
    drag_handle(multitrack_view, 70)
    chosen = multitrack_view.header_width()
    assert window.work_view.settings.multitrack_header_width == chosen
    window.open_work(band_work)
    qtbot.waitUntil(lambda: "piano" in window.work_view.multitrack.view.headers, timeout=15000)
    QApplication.processEvents()
    assert window.work_view.multitrack.view.header_width() == chosen
    window.work_view.settings.store.sync()
    again = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert again.multitrack_header_width == chosen
