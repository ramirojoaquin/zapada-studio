"""First play when opening a multitrack work (R5-A): it sounds from the first click, and also when opening and closing a
part. The video widget of the real app only has a render context once shown (QRhi does not run in offscreen), so
the test imitates it: it is ready on the turn after its first Show, if it stays visible. mpv without audio output;
the mixer with its null output."""
from __future__ import annotations

from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QEvent, QObject, QSettings, QTimer
from PySide6.QtWidgets import QMessageBox
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.player import mpv_video
from zapada.app.settings import AppSettings
from zapada.audio.mix_state import MixState, PartMode, YourPart, save_mix_state

pytestmark = pytest.mark.usefixtures("process_pool")


class RenderContextSimulator(QObject):
    """Like QRhi: the render context is born on the first frame of a widget in view; hidden, it is never born."""

    def __init__(self, video) -> None:
        super().__init__(video)
        self.video = video
        self.is_ready = False
        video.installEventFilter(self)
        video.is_ready_for_playback = lambda: self.is_ready

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Show:
            QTimer.singleShot(0, self._create_context)
        return False

    def _create_context(self) -> None:
        if self.video.isVisible() and not self.is_ready:
            self.is_ready = True
            self.video.render_ready.emit()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    install_language("en")
    monkeypatch.setenv("ZAPADA_AUDIO_DEVICE", "null")
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: pytest.fail(f"aviso: {args[1:]}"))
    monkeypatch.setattr(mpv_video, "is_headless", lambda: True)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    main.resize(1600, 1000)
    main.show()
    yield main
    main.work_view.shutdown()


def silenced_vocals_work(root: Path) -> Path:
    """A work of 3 instruments with the main voice silenced with Play along, like the one the person opens."""
    paths = make_mix_work(root, seconds=12.0, with_video=True)
    save_mix_state(paths, MixState(your_part=YourPart("vocals", PartMode.MUTED), is_your_part_enabled=True))
    return root


def peak_after_play(qtbot, window) -> float:
    controller = window.work_view.controller
    peaks: list[float] = []
    controller.master_levels_changed.connect(lambda pair: peaks.append(max(pair)))
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: controller.clock.is_playing, timeout=5000)
    qtbot.waitUntil(lambda: any(peaks), timeout=8000)
    return max(peaks)


def open_and_wait(qtbot, window, root: Path):
    simulator = RenderContextSimulator(window.work_view.video)
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: simulator.is_ready, timeout=5000)
    qtbot.waitUntil(lambda: window.work_view.controller.player.path is not None, timeout=5000)
    return window.work_view.controller


def test_the_first_play_of_a_multitrack_work_sounds(qtbot, window, tmp_path):
    open_and_wait(qtbot, window, silenced_vocals_work(tmp_path / "work"))
    assert window.work_view.multitrack.is_multitrack()
    qtbot.waitUntil(lambda: not window.work_view.stage.isVisible(), timeout=5000)
    assert peak_after_play(qtbot, window) > 0.0


def test_it_still_sounds_after_opening_and_closing_a_part(qtbot, window, tmp_path):
    controller = open_and_wait(qtbot, window, silenced_vocals_work(tmp_path / "work"))
    assert peak_after_play(qtbot, window) > 0.0
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: not controller.clock.is_playing, timeout=5000)
    window.work_view.open_part("guitar")
    qtbot.waitUntil(lambda: window.work_view.stage.isVisible(), timeout=5000)
    window.work_view.show_all_parts()
    qtbot.waitUntil(lambda: not window.work_view.stage.isVisible(), timeout=5000)
    assert peak_after_play(qtbot, window) > 0.0


def test_the_original_recording_sounds_from_the_first_play(qtbot, window, tmp_path):
    """Without changes in the mix the original audio sounds through mpv: without silence, with volume and advancing."""
    root = tmp_path / "work"
    make_mix_work(root, seconds=12.0, with_video=True)
    controller = open_and_wait(qtbot, window, root)
    assert controller.is_original_active()
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: controller.player.time_pos is not None and controller.player.time_pos > 0.3, timeout=8000)
    assert not controller.player.mute and controller.player.volume > 0 and not controller.player.pause


def peak_or_position_advances(qtbot, window, controller) -> bool:
    """It sounds if the mix gives level through the mixer or, with the original, if mpv advances with volume and without
    silence."""
    start = controller.player.time_pos or 0.0
    peaks: list[float] = []
    controller.master_levels_changed.connect(lambda pair: peaks.append(max(pair)))
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: controller.clock.is_playing, timeout=5000)
    if controller.is_mix_sounding:
        qtbot.waitUntil(lambda: any(peaks), timeout=8000)
        return max(peaks) > 0.0
    qtbot.waitUntil(lambda: (controller.player.time_pos or 0.0) > start + 0.3, timeout=8000)
    return not controller.player.mute and controller.player.volume > 0
