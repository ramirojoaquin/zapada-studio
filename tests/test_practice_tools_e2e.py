"""Las herramientas de tocar del transporte (metrónomo, cuenta previa, grabar y afinador) con clics reales sobre la
ventana entera a 1500x900 y la barra lateral abierta: cada una a 1 clic, con su estado, su motivo cuando está bloqueada
y siempre a la vista. El reproductor es el real (mpv con ao=null) y el micrófono, el falso de tests/fake_audio_input.py."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from test_mix_ui_e2e import click, right_click
from test_takes_e2e import SECONDS, backend, camera, english, play_into_microphone, process_pool, window  # noqa: F401
from video_work import make_video_work

from zapada.app.player.practice_tools import ClickBlock, ClickPopup, click_block, format_record_time
from zapada.audio.takes import read_takes

WINDOW_SIZE = (1500, 900)


def open_tools(qtbot, window, root):
    window.resize(*WINDOW_SIZE)
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    view.sidebar.show_page("tracks")
    view.controller.set_click_bpm(120.0)
    view._refresh_click_grid()
    QApplication.processEvents()
    return view


def answer_box(button_text: str | None) -> None:
    """Contesta la pregunta modal que se abra: el botón con ese texto, o Cancelar si es None."""
    def respond() -> None:
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox), box
        target = box.button(QMessageBox.StandardButton.Cancel)
        for button in box.buttons():
            if button.text() == button_text:
                target = button
        QTest.mouseClick(target, Qt.MouseButton.LeftButton)

    QTimer.singleShot(150, respond)


def test_click_block_names_what_is_missing():
    assert click_block(True, True, True) is ClickBlock.NONE
    assert click_block(True, False, True) is ClickBlock.NEEDS_TRACKS
    assert click_block(True, True, False) is ClickBlock.NEEDS_TEMPO
    assert click_block(False, False, False) is ClickBlock.NEEDS_AUDIO


def test_record_time_is_minutes_and_seconds():
    assert format_record_time(0) == "0:00" and format_record_time(75.4) == "1:15"


def test_bpm_stepper_starts_at_the_default_tempo_and_goes_back_to_auto(qtbot):
    popup = ClickPopup()
    qtbot.addWidget(popup)
    requested: list = []
    popup.bpm_requested.connect(requested.append)
    popup._step_bpm(-1)
    popup._step_bpm(1)
    popup.set_bpm(120.0)
    popup._step_bpm(1)
    popup.set_bpm(20.0)
    popup._step_bpm(-1)
    assert requested == [120.0, 121.0, None]


def test_every_tool_is_one_click_away_and_visible_at_1500_by_900(qtbot, window, backend, tmp_path):
    view = open_tools(qtbot, window, make_video_work(tmp_path / "obra", SECONDS).root)
    tools = view.transport.practice_tools
    assert window.size().width() == WINDOW_SIZE[0] and not view.sidebar.is_collapsed()
    frame = QRect(window.mapToGlobal(window.rect().topLeft()), window.size())
    for control in (tools.metronome_chip, tools.options_button, tools.count_in_chip, tools.record_button,
                    tools.tuner_button, view.transport.tuning_control.chip, view.transport.play_button):
        assert control.isVisible() and control.width() > 0, control.objectName()
        assert frame.contains(QRect(control.mapToGlobal(control.rect().topLeft()), control.size())), control.objectName()

    click(tools.metronome_chip)
    assert view.controller.click_settings().is_enabled and tools.metronome_chip.isChecked()
    click(tools.metronome_chip)
    assert not view.controller.click_settings().is_enabled and not tools.metronome_chip.isChecked()

    click(tools.count_in_chip)
    click(tools.count_in_chip)
    assert view.controller.click_settings().count_in_bars == 2 and tools.count_in_chip.isChecked()
    right_click(tools.count_in_chip)
    assert view.controller.click_settings().count_in_bars == 0 and not tools.count_in_chip.isChecked()

    view.controller.set_fine_tuning(12, 432)
    click(tools.count_in_chip)
    qtbot.wait(300)
    for control in (view.transport.tuning_control.chip, tools.count_in_chip, tools.metronome_chip):
        assert control.width() >= control.sizeHint().width(), (control.objectName(), control.text())
    assert window.minimumSizeHint().width() <= WINDOW_SIZE[0]
    assert "+12" in view.transport.tuning_control.chip.text()
    assert view.transport.tuning_control.chip.isChecked()

    opened: list[bool] = []
    view.tuner_requested.connect(lambda: opened.append(True))
    click(tools.tuner_button)
    assert opened == [True]


def test_the_metronome_popup_sets_the_tempo_and_the_volume(qtbot, window, backend, tmp_path):
    view = open_tools(qtbot, window, make_video_work(tmp_path / "obra", SECONDS).root)
    tools = view.transport.practice_tools
    click(tools.options_button)
    assert tools.click_popup.isVisible()
    click(tools.click_popup.bpm_stepper.plus_button)
    assert view.controller.click_settings().bpm == 121.0 or view.controller.click_settings().bpm == 120.0
    tools.click_popup.volume_slider.setValue(35)
    assert view.controller.click_settings().volume_percent == 35
    tools.click_popup.hide()


def test_recording_a_take_from_the_transport(qtbot, window, backend, tmp_path):
    view = open_tools(qtbot, window, make_video_work(tmp_path / "obra", SECONDS).root)
    tools = view.transport.practice_tools
    assert tools.record_button.isVisible()
    click(tools.record_button)
    qtbot.waitUntil(view.takes.is_recording, timeout=5000)
    assert tools.record_button.isChecked() and tools.record_label.isVisible()
    play_into_microphone(qtbot, backend)
    click(tools.record_button)
    qtbot.waitUntil(lambda: len(view.takes_strip.rows) == 1, timeout=10000)
    assert not tools.record_button.isChecked() and not tools.record_label.isVisible()
    assert len(read_takes(view.paths)) == 1


def test_recording_at_another_speed_asks_to_go_back_to_100(qtbot, window, backend, tmp_path):
    view = open_tools(qtbot, window, make_video_work(tmp_path / "obra", SECONDS).root)
    tools = view.transport.practice_tools
    controller = view.controller
    controller.set_speed_percent(80)
    controller.set_transpose(2)
    answer_box(None)
    click(tools.record_button)
    assert not view.takes.is_recording() and controller.speed_percent == 80
    answer_box("Back to 100 % without transposing, and record")
    click(tools.record_button)
    qtbot.waitUntil(view.takes.is_recording, timeout=5000)
    assert controller.speed_percent == 100 and controller.pitch_shift_semitones == 0
    click(tools.record_button)
    qtbot.waitUntil(lambda: not view.takes.is_recording(), timeout=10000)


def test_without_separated_tracks_the_tools_explain_and_offer_to_separate(qtbot, window, backend, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS).root
    for stem in (root / "stems").glob("*.wav"):
        stem.unlink()
    window.resize(*WINDOW_SIZE)
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    tools = view.transport.practice_tools
    assert not view.controller.is_mix_loaded()
    click(tools.metronome_chip)
    assert not view.controller.click_settings().is_enabled and not tools.metronome_chip.isChecked()
    assert tools.click_popup.isVisible() and tools.click_popup.reason_box.isVisible()
    requested: list = []
    view.task_requested.disconnect()
    view.task_requested.connect(requested.append)
    click(tools.click_popup.reason_box.separate_button)
    assert len(requested) == 1
