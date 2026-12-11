"""Right click on a control with a value: it goes back to its default value and notifies like a user change."""
import pytest
from PySide6.QtCore import QObject, QPoint, QSettings, Signal
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.player.controller import DEFAULT_MIX_BALANCE
from zapada.app.player.listening import DEFAULT_LISTENING_MODE, ListeningMode
from zapada.app.player.practice import DEFAULT_REPETITIONS, DEFAULT_START_PERCENT, DEFAULT_STEP_PERCENT
from zapada.app.ui.reset_default import reset_hint
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT, DEFAULT_VOLUME_PERCENT
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS, DEFAULT_SPECTROGRAM_OPACITY_PERCENT


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def right_click(widget: QWidget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def assert_track(*widgets: QWidget) -> None:
    for widget in widgets:
        assert reset_hint().split(":")[0] in widget.toolTip()


@pytest.fixture
def transport(qtbot):
    from zapada.app.player.transport import TransportBar
    bar = TransportBar(PlaybackClock())
    qtbot.addWidget(bar)
    return bar


def test_speed_goes_back_to_100_from_the_slider_and_the_buttons(transport, qtbot):
    control = transport.speed_control
    control.set_speed(70)
    for child in (control, control.slider, control.minus_button, control.value_button):
        with qtbot.waitSignal(transport.speed_requested) as signal:
            right_click(child)
        assert signal.args == [DEFAULT_SPEED_PERCENT]
    assert "Back to 100%" in control.value_button.toolTip()
    assert_track(control, control.slider, control.minus_button, control.value_button)


def test_transposition_asks_for_the_reset_from_anywhere_in_the_stepper(transport, qtbot):
    for child in (transport.transpose_stepper, transport.transpose_stepper.plus_button,
                 transport.transpose_stepper.value_label):
        with qtbot.waitSignal(transport.transpose_reset_requested):
            right_click(child)
    assert "Ctrl+0" in transport.transpose_stepper.toolTip()
    assert_track(transport.transpose_stepper)


def test_volume_returns_to_the_default_value(transport, qtbot):
    transport.volume.slider.setValue(20)
    for child in (transport.volume, transport.volume.slider):
        transport.volume.slider.setValue(20)
        with qtbot.waitSignal(transport.volume.volume_changed) as signal:
            right_click(child)
        assert signal.args == [DEFAULT_VOLUME_PERCENT]
    assert_track(transport.volume, transport.volume.mute_button)


def test_what_is_heard_goes_back_to_original(transport, qtbot):
    transport.set_listening(ListeningMode.BOTH)
    for child in (transport.listening, transport.listening.button(ListeningMode.BOTH.value)):
        transport.set_listening(ListeningMode.BOTH)
        with qtbot.waitSignal(transport.listening_requested) as signal:
            right_click(child)
        assert signal.args == [DEFAULT_LISTENING_MODE]
        assert transport.listening.current() == DEFAULT_LISTENING_MODE.value
    assert_track(transport.listening, transport.listening.button(ListeningMode.BOTH.value))


def test_notes_bar_restores_opacity_lookahead_and_view(qtbot):
    from zapada.app.work.stage_bars import RollToolbar
    bar = RollToolbar()
    qtbot.addWidget(bar)
    bar.spectrogram_slider.setValue(30)
    with qtbot.waitSignal(bar.spectrogram_slider.valueChanged):
        right_click(bar.spectrogram_slider)
    assert bar.spectrogram_slider.value() == DEFAULT_SPECTROGRAM_OPACITY_PERCENT

    bar.lookahead_slider.setValue(20)
    with qtbot.waitSignal(bar.lookahead_requested) as signal:
        right_click(bar.lookahead_slider)
    assert signal.args == [DEFAULT_LOOKAHEAD_SECONDS]
    bar.set_default_lookahead(6.0)
    with qtbot.waitSignal(bar.lookahead_requested) as signal:
        right_click(bar.lookahead_slider)
    assert signal.args == [6.0]

    bar.view_mode.choose("falling")
    with qtbot.waitSignal(bar.view_mode.selected) as signal:
        right_click(bar.view_mode.button("falling"))
    assert signal.args == ["scroll"] and bar.view_mode.current() == "scroll"
    assert_track(bar.spectrogram_slider, bar.lookahead_slider, bar.view_mode)
    assert "Spectrogram opacity" in bar.spectrogram_slider.toolTip()


def test_practice_restores_the_three_fields(qtbot):
    from zapada.app.work.panels import PracticePanel

    class Signals(QObject):
        practice_changed = Signal()
        loop_changed = Signal(object, object)

        practice = None

        def has_loop(self):
            return False

    panel = PracticePanel(Signals())
    qtbot.addWidget(panel)
    for field, valor in ((panel.start_spin, DEFAULT_START_PERCENT), (panel.step_spin, DEFAULT_STEP_PERCENT),
                         (panel.repetitions_spin, DEFAULT_REPETITIONS)):
        field.setValue(field.maximum())
        for child in (field, field.lineEdit()):
            field.setValue(field.maximum())
            with qtbot.waitSignal(field.valueChanged):
                right_click(child)
            assert field.value() == valor
        assert_track(field)


def test_balance_returns_to_the_center(qtbot):
    from zapada.app.work.panels import AudioPanel
    panel = AudioPanel()
    qtbot.addWidget(panel)
    panel.balance_slider.setValue(5)
    with qtbot.waitSignal(panel.balance_changed) as signal:
        right_click(panel.balance_slider)
    assert signal.args == [DEFAULT_MIX_BALANCE]
    assert_track(panel.balance_slider)


def test_settings_restore_the_lookahead(qtbot, tmp_path):
    from zapada.app.dialogs.settings_dialog import SettingsDialog
    from zapada.app.settings import AppSettings
    settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.lookahead_spin.setValue(9.0)
    with qtbot.waitSignal(dialog.lookahead_spin.valueChanged):
        right_click(dialog.lookahead_spin.lineEdit())
    assert dialog.lookahead_spin.value() == DEFAULT_LOOKAHEAD_SECONDS
    assert_track(dialog.lookahead_spin)


def test_a_right_click_that_is_not_from_the_mouse_does_not_reset(transport):
    transport.speed_control.set_speed(70)
    received = []
    transport.speed_requested.connect(received.append)
    QApplication.sendEvent(transport.speed_control.slider,
                           QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(2, 2), QPoint(2, 2)))
    assert received == []


def test_rewriting_the_tooltip_keeps_the_reset_line(qtbot):
    from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint

    widget = QWidget()
    qtbot.addWidget(widget)
    widget.setToolTip("Volume: 50 %")
    enable_reset_on_right_click(widget, lambda: None, "100 %")
    hint = widget.toolTip().split("\n")[1:]
    assert hint
    set_tooltip_keeping_reset_hint(widget, "Volume: 80 %")
    assert widget.toolTip().split("\n") == ["Volume: 80 %", *hint]
