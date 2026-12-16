"""Settings > Audio with real clicks: the driver, the output and the buffer are chosen in their drop-down lists, the
track mix reopens its stream with them where it was playing, an output that does not open brings the previous one
back with the reason, Save keeps the choice and the stuttering notice opens Settings at this section. The device list
is a stand-in and the streams are the null ones: nothing sounds."""
from __future__ import annotations

import multiprocessing
import os
import threading

import pytest
from fake_sound_library import FakeSoundLibrary
from mix_work import RATE, make_mix_work
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QScrollArea

from zapada.app import main_window
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.player.track_mixer import TrackMixer
from zapada.app.settings import AppSettings
from zapada.app.ui.toasts import Toast
from zapada.audio import output_devices
from zapada.audio.audio_output import NullStream
from zapada.audio.mix_host import MixHost, serve_mix
from zapada.audio.output_devices import OutputSettings
from zapada.errors import CodedError
from zapada.separation.stems import read_manifest

JACK = "JACK Audio Connection Kit"


@pytest.fixture
def settings(tmp_path, monkeypatch) -> AppSettings:
    monkeypatch.setattr(output_devices, "sound_library", FakeSoundLibrary)
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


class RecordingStreams:
    """The streams the mixer opens: null ones that run the callback, except for the output that is broken."""

    def __init__(self) -> None:
        self.opened: list[dict] = []

    def __call__(self, settings: OutputSettings | None = None, **options):
        if settings is not None and settings.device == "Broken output":
            raise CodedError("mix-device-failed", "Device unavailable [PaErrorCode -9996]")
        self.opened.append({"settings": settings, **options})
        return NullStream(**options)


@pytest.fixture
def playing_mixer(qtbot, tmp_path):
    """A track mixer (in a thread) playing a short work, with its position reports collected."""
    streams = RecordingStreams()

    def start_host():
        app_end, mixer_end = multiprocessing.Pipe()
        thread = threading.Thread(target=serve_mix, args=(mixer_end, os.getppid(), MixHost(streams)), daemon=True)
        thread.start()
        return app_end, thread.join

    mixer = TrackMixer(host_starter=start_host)
    positions: list[float] = []
    mixer.position_reported.connect(lambda seconds, *_rest: positions.append(seconds))
    paths = make_mix_work(tmp_path / "work", seconds=30.0)
    manifest = read_manifest(paths.stems_manifest_file)
    stems = {stem.name: str(paths.stems_dir / stem.file) for stem in manifest.stems}
    with qtbot.waitSignal(mixer.loaded, timeout=10000):
        mixer.send("load", stems, RATE, {name: 1.0 for name in stems}, (1.0, 0, False))
    for command in (("seek", 5.0, False), ("play", True), ("open",)):
        mixer.send(*command)
    qtbot.waitUntil(lambda: len(positions) > 3, timeout=5000)
    yield mixer, streams, positions
    mixer.shutdown()


def choose(qtbot, combo: QComboBox, data: object) -> None:
    """Opens the drop-down list with a click and clicks the item."""
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    view = combo.view()
    qtbot.waitUntil(view.isVisible, timeout=3000)
    # The list ignores a release that comes too soon after it opened (a click that only meant to open it).
    qtbot.wait(QApplication.doubleClickInterval() + 50)
    index = combo.findData(data)
    assert index >= 0, data
    rect = view.visualRect(view.model().index(index, 0))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center())
    qtbot.waitUntil(lambda: not view.isVisible(), timeout=3000)
    assert combo.currentData() == data


def open_dialog(qtbot, settings: AppSettings, mixer: TrackMixer) -> SettingsDialog:
    dialog = SettingsDialog(settings, audio_output=mixer)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.show_audio_section()
    return dialog


def test_driver_and_buffer_chosen_with_clicks_reopen_the_mix_where_it_was(qtbot, settings, playing_mixer):
    mixer, streams, positions = playing_mixer
    dialog = open_dialog(qtbot, settings, mixer)
    assert [dialog.driver_combo.itemText(index) for index in range(dialog.driver_combo.count())] == [
        "System default", "ALSA", JACK]
    assert dialog.buffer_combo.currentText() == "Automatic"
    assert dialog.buffer_combo.itemText(dialog.buffer_combo.findData(512)) == "512 frames (11.6 ms)"
    with qtbot.waitSignal(mixer.output_changed, timeout=5000):
        choose(qtbot, dialog.driver_combo, JACK)
    assert [dialog.output_device_combo.itemText(index) for index in range(dialog.output_device_combo.count())] == [
        "System default", "system", "Broken output"]
    assert streams.opened[-1]["settings"] == OutputSettings(JACK, "", 0)
    before = positions[-1]
    with qtbot.waitSignal(mixer.output_changed, timeout=5000):
        choose(qtbot, dialog.buffer_combo, 2048)
    reopened = streams.opened[-1]
    assert reopened["settings"] == OutputSettings(JACK, "", 2048)
    assert reopened["blocksize"] == 2048 and reopened["latency"] == pytest.approx(2 * 2048 / RATE)
    assert dialog.output_latency_label.text() == "Latency 92.9 ms"
    count = len(positions)
    qtbot.waitUntil(lambda: len(positions) > count + 3, timeout=5000)
    assert before <= positions[-1] < before + 3.0
    with qtbot.waitSignal(mixer.output_failed, timeout=5000):
        choose(qtbot, dialog.output_device_combo, "Broken output")
    assert dialog.output_device_combo.currentData() == "" and dialog.buffer_combo.currentData() == 2048
    assert "previous one is back" in dialog.status_label.text()
    assert streams.opened[-1]["settings"] == OutputSettings(JACK, "", 2048)
    save = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
    QTest.mouseClick(save, Qt.MouseButton.LeftButton)
    dialog.save()
    assert settings.audio_output == OutputSettings(JACK, "", 2048)


def test_cancel_puts_back_the_output_there_was(qtbot, settings, playing_mixer):
    mixer, streams, _positions = playing_mixer
    dialog = open_dialog(qtbot, settings, mixer)
    with qtbot.waitSignal(mixer.output_changed, timeout=5000):
        choose(qtbot, dialog.buffer_combo, 1024)
    assert streams.opened[-1]["blocksize"] == 1024
    cancel = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
    with qtbot.waitSignal(mixer.output_changed, timeout=5000):
        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
    assert streams.opened[-1]["settings"] == OutputSettings() and streams.opened[-1]["blocksize"] == 512
    assert settings.audio_output == OutputSettings()


def is_in_view(scroll: QScrollArea, widget) -> bool:
    viewport = scroll.viewport()
    top = widget.mapTo(viewport, QPoint(0, 0)).y()
    return top >= 0 and top + widget.height() <= viewport.height()


def test_the_stuttering_notice_opens_settings_at_the_audio_section_once(qtbot, settings, monkeypatch):
    shown: list[SettingsDialog] = []

    def show_without_waiting(dialog) -> bool:
        shown.append(dialog)
        dialog.show()
        return False

    monkeypatch.setattr(main_window, "run_dialog", show_without_waiting)
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.show()
    window.track_mixer.underflowed.emit(2)
    assert not window.findChildren(Toast)
    window.track_mixer.underflowed.emit(3)
    toasts = window.toasts.toasts()
    assert len(toasts) == 1
    assert "Playback is stuttering. A larger audio buffer can help." in [
        label.text() for label in toasts[0].findChildren(QLabel)]
    button = toasts[0].action_buttons[0]
    assert button.text() == "Audio settings"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(shown) == 1 and shown[0].audio_title is not None
    qtbot.waitUntil(lambda: shown[0].focusWidget() is shown[0].buffer_combo, timeout=3000)
    # The section is far down a long page: the page scrolled until its title and its last caption are in view.
    scroll = shown[0].findChild(QScrollArea)
    assert scroll.verticalScrollBar().value() > 0
    assert is_in_view(scroll, shown[0].audio_title) and is_in_view(scroll, shown[0].buffer_row.parentWidget())
    shown[0].reject()
    window.track_mixer.underflowed.emit(20)
    assert len(window.toasts.toasts()) == 0
    window.work_view.shutdown()
