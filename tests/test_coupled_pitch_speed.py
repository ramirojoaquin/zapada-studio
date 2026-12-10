"""Coupled pitch and tempo (like a turntable) against the independent mode."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from test_audio_only_work import make_media_work

from zapada.app.i18n import install_language
from zapada.app.player.controller import PlayerController
from zapada.app.player.mpv_video import build_mpv_options, create_mpv
from zapada.app.player.pitch_speed import (
    HIGH_QUALITY_RESAMPLER,
    STRETCH_FILTER,
    apply_audio_settings,
    coupled_rate,
    coupled_speed_percent,
    plan_audio,
    transpose_to_pitch_ratio,
)
from zapada.app.player.practice import PracticeSession
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader

BUTTON = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


class FakeMpv:
    """Fake mpv: it keeps each property assigned to it, in order, and carries the `af` filter chain asked for with
    `command("af", "set", ...)`. It starts with the stretching filter, like the app's mpv."""

    def __init__(self) -> None:
        object.__setattr__(self, "assigned", [])
        object.__setattr__(self, "commands", [])
        object.__setattr__(self, "af", [{"name": "rubberband"}])

    def command(self, *command) -> None:
        self.commands.append(command)
        if command[:2] == ("af", "set"):
            object.__setattr__(self, "af", [{"name": "rubberband"}] if command[2] else [])

    def observe_property(self, *_args) -> None:
        return None

    def command_async(self, *_command, callback=None) -> None:
        return None

    def register_event_callback(self, _callback) -> None:
        return None

    def __setattr__(self, name: str, value) -> None:
        self.assigned.append((name, value))
        object.__setattr__(self, name, value)


@pytest.fixture
def controller():
    return PlayerController(FakeMpv())


def test_the_coupled_ratio_is_the_pitch_ratio():
    assert coupled_rate(0) == 1.0
    assert coupled_rate(-1) == pytest.approx(2 ** (-1 / 12))
    assert coupled_rate(7) == transpose_to_pitch_ratio(7)
    assert [coupled_speed_percent(n) for n in (-12, -1, 0, 1, 12)] == [50, 94, 100, 106, 200]


def test_coupled_plan_stretches_by_resampling_and_leaves_the_engine_pitch():
    plan = plan_audio(True, 80, -2)
    assert plan.speed == pytest.approx(2 ** (-2 / 12))
    assert plan.pitch_ratio == 1.0 and plan.is_pitch_corrected is False


def test_independent_plan_uses_the_own_speed_and_corrects_the_pitch():
    plan = plan_audio(False, 80, -2)
    assert plan.speed == 0.8
    assert plan.pitch_ratio == pytest.approx(2 ** (-2 / 12)) and plan.is_pitch_corrected is True


def test_mpv_starts_with_the_high_quality_resampling():
    assert build_mpv_options(headless=True)["audio_swresample_o"] == HIGH_QUALITY_RESAMPLER


def test_mpv_starts_in_independent_mode_with_rubber_band_r3():
    options = build_mpv_options(headless=True)
    assert options["af"] == STRETCH_FILTER and options["audio_pitch_correction"] is True
    assert STRETCH_FILTER.startswith("rubberband=engine=finer:")


def chain(controller) -> list[str]:
    return [entry["name"] for entry in controller.player.af]


def test_independent_stretches_with_rubber_band_and_coupled_has_no_filter(controller):
    controller.set_speed_percent(80)
    controller.set_transpose(2)
    assert chain(controller) == ["rubberband"]
    controller.set_coupled(True)
    assert chain(controller) == [] and controller.player.audio_pitch_correction is False
    controller.set_coupled(False)
    assert chain(controller) == ["rubberband"] and controller.player.audio_pitch_correction is True


def test_changing_the_speed_or_the_pitch_does_not_rebuild_the_filter_chain(controller):
    for percent in (95, 90, 100, 105):
        controller.set_speed_percent(percent)
    for semitones in (1, 2, 0):
        controller.set_transpose(semitones)
    assert controller.player.commands == []
    assert controller.player.speed == 1.05 and controller.player.pitch == 1.0


def test_the_mode_change_sets_the_filter_once_and_before_the_speed(controller):
    controller.set_coupled(True)
    controller.set_transpose(3)
    controller.set_coupled(False)
    controller.set_coupled(True)
    assert controller.player.commands == [("af", "set", ""), ("af", "set", STRETCH_FILTER), ("af", "set", "")]


def test_at_100_and_0_semitones_the_filter_stays_in_place(controller):
    controller.set_speed_percent(100)
    controller.set_transpose(0)
    assert chain(controller) == ["rubberband"] and controller.player.commands == []


def test_apply_audio_settings_is_idempotent_with_the_chain(controller):
    for _ in range(3):
        apply_audio_settings(controller.player, plan_audio(True, 100, 1))
    assert controller.player.commands == [("af", "set", "")]


def test_real_mpv_applies_each_mode_in_its_chain():
    player = create_mpv(headless=True)
    try:
        assert [entry["name"] for entry in player.af] == ["rubberband"]
        apply_audio_settings(player, plan_audio(False, 80, 3))
        assert [entry["name"] for entry in player.af] == ["rubberband"]
        assert player.speed == pytest.approx(0.8) and player.pitch == pytest.approx(2 ** (3 / 12))
        assert player.audio_pitch_correction is True
        apply_audio_settings(player, plan_audio(True, 80, 3))
        assert list(player.af) == [] and player.audio_pitch_correction is False
        assert player.pitch == 1.0 and player.speed == pytest.approx(2 ** (3 / 12))
        apply_audio_settings(player, plan_audio(False, 90, 0))
        assert [entry["name"] for entry in player.af] == ["rubberband"] and player.speed == pytest.approx(0.9)
    finally:
        player.terminate()


def test_coupled_asks_mpv_for_pure_resampling(controller):
    controller.set_speed_percent(80)
    controller.player.assigned.clear()
    controller.set_coupled(True)
    controller.set_transpose(-2)
    final = dict(controller.player.assigned)
    assert final["audio_pitch_correction"] is False and final["pitch"] == 1.0
    assert chain(controller) == []
    assert final["speed"] == pytest.approx(2 ** (-2 / 12))
    assert controller.clock.speed == pytest.approx(2 ** (-2 / 12))
    assert controller.speed_percent == 89
    assert controller.independent_speed_percent == 80


def test_uncoupling_restores_the_own_speed_and_the_corrected_pitch(controller):
    controller.set_speed_percent(80)
    controller.set_coupled(True)
    controller.set_transpose(3)
    controller.player.assigned.clear()
    controller.set_coupled(False)
    final = dict(controller.player.assigned)
    assert final["audio_pitch_correction"] is True
    assert final["pitch"] == pytest.approx(2 ** (3 / 12)) and final["speed"] == 0.8
    assert controller.clock.speed == 0.8 and controller.speed_percent == 80


def test_when_coupled_the_manual_speed_is_only_remembered(controller):
    controller.set_coupled(True)
    controller.player.assigned.clear()
    controller.set_speed_percent(60)
    assert controller.player.assigned == []
    assert controller.independent_speed_percent == 60
    controller.set_coupled(False)
    assert controller.speed_percent == 60 and controller.player.speed == 0.6


def test_the_mode_change_does_not_touch_the_position_pause_or_reload(controller):
    controller.clock.jump(12.0)
    controller.clock.set_playing(True)
    before = controller.clock.now()
    controller.set_coupled(True)
    controller.set_transpose(2)
    controller.set_coupled(False)
    names = {name for name, _ in controller.player.assigned}
    assert names <= {"audio_pitch_correction", "pitch", "speed"}
    assert abs(controller.clock.now() - before) < 0.5
    assert controller.clock.is_playing


def test_the_live_piano_follows_the_coupled_transposition(controller):
    class FakeLive:
        def __init__(self):
            self.transposes = []

        def set_transpose(self, semitones):
            self.transposes.append(semitones)

    live = FakeLive()
    controller.live_piano = live
    controller.set_coupled(True)
    controller.set_transpose(-3)
    assert live.transposes == [-3] and controller.clock.speed == pytest.approx(2 ** (-3 / 12))


def test_the_transposition_is_clamped_and_the_coupled_speed_reaches_50_and_200(controller):
    controller.set_coupled(True)
    controller.set_transpose(99)
    assert controller.transpose_semitones == 12 and controller.speed_percent == 200
    controller.set_transpose(-99)
    assert controller.transpose_semitones == -12 and controller.speed_percent == 50


def test_progressive_practice_uncouples_and_coupling_stops_it(controller):
    controller.loop_start, controller.loop_end = 1.0, 3.0
    controller.set_coupled(True)
    assert controller.start_practice(PracticeSession(60, 5, 2)) is True
    assert controller.is_coupled is False and controller.speed_percent == 60
    controller.set_coupled(True)
    assert controller.practice is None


def test_the_coupled_state_is_remembered_per_work(tmp_path):
    app_settings = AppSettings(QSettings(str(tmp_path / "a.ini"), QSettings.Format.IniFormat))
    first, second = tmp_path / "uno", tmp_path / "otro"
    app_settings.set_work_state(first, 1.0, 80, True)
    app_settings.set_work_state(second, 1.0, 90)
    assert app_settings.work_is_coupled(first) and not app_settings.work_is_coupled(second)
    assert app_settings.work_speed(first) == 80


@pytest.fixture
def view(qtbot, tmp_path):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    widget = WorkView(JobQueue(), settings)
    qtbot.addWidget(widget)
    widget.resize(1400, 800)
    widget.show()
    yield widget
    widget.shutdown()


def open_midi_work(qtbot, view, tmp_path):
    work = make_media_work(tmp_path / "obra", "midi", has_audio=False)
    view.open_work(work)
    qtbot.waitUntil(lambda: view.controller.clock.duration > 0, timeout=10000)
    return work


def test_e2e_the_link_couples_the_transposition_with_the_speed(qtbot, view, tmp_path):
    open_midi_work(qtbot, view, tmp_path)
    transport = view.transport
    QTest.mouseClick(transport.speed_control.plus_button, BUTTON)
    assert transport.speed_control.value_button.text() == "105%"
    QTest.mouseClick(transport.couple_button, BUTTON)
    assert view.controller.is_coupled and transport.couple_button.isChecked()
    assert not transport.speed_control.isEnabled()
    assert "follows the transposition" in transport.speed_control.toolTip()
    QTest.mouseClick(transport.transpose_stepper.minus_button, BUTTON)
    assert view.controller.transpose_semitones == -1
    assert transport.speed_control.value_button.text() == "94%"
    assert view.controller.clock.speed == pytest.approx(2 ** (-1 / 12))
    assert view.controller.player.pitch == 1.0 and view.controller.player.audio_pitch_correction is False
    assert list(view.controller.player.af) == []
    QTest.mouseClick(transport.transpose_stepper.plus_button, BUTTON)
    QTest.mouseClick(transport.transpose_stepper.plus_button, BUTTON)
    assert transport.speed_control.value_button.text() == "106%"
    QTest.mouseClick(transport.couple_button, BUTTON)
    assert not view.controller.is_coupled and transport.speed_control.isEnabled()
    assert transport.speed_control.value_button.text() == "105%"
    assert view.controller.clock.speed == pytest.approx(1.05)
    assert view.controller.player.audio_pitch_correction is True
    assert [entry["name"] for entry in view.controller.player.af] == ["rubberband"]
    assert view.controller.player.pitch == pytest.approx(2 ** (1 / 12))


def test_e2e_the_coupled_mode_is_remembered_when_the_work_reopens(qtbot, view, tmp_path):
    work = open_midi_work(qtbot, view, tmp_path)
    QTest.mouseClick(view.transport.speed_control.plus_button, BUTTON)
    QTest.mouseClick(view.transport.couple_button, BUTTON)
    QTest.mouseClick(view.transport.transpose_stepper.plus_button, BUTTON)
    view.close_work()
    assert view.settings.work_is_coupled(work) and view.settings.work_speed(work) == 105
    view.open_work(work)
    qtbot.waitUntil(lambda: view.controller.clock.duration > 0, timeout=10000)
    assert view.controller.is_coupled and view.transport.couple_button.isChecked()
    assert not view.transport.speed_control.isEnabled()
    QTest.mouseClick(view.transport.couple_button, BUTTON)
    assert view.transport.speed_control.value_button.text() == "105%"


def test_e2e_coupled_the_keys_follow_the_transposition_and_the_clock_the_speed(qtbot, view, tmp_path):
    open_midi_work(qtbot, view, tmp_path)
    QTest.mouseClick(view.transport.couple_button, BUTTON)
    for _ in range(2):
        QTest.mouseClick(view.transport.transpose_stepper.plus_button, BUTTON)
    assert view.roll.transpose_semitones == 2
    assert view.controller.clock.speed == pytest.approx(2 ** (2 / 12))
