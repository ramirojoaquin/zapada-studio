"""Live sound of every instrument with real clicks over the real window: a cheap track switched to MIDI sounds live at
once, with no render and no render progress; one over the CPU limit shows the render progress and is rendered; a live
voice that fails falls back to its render. The live host runs in a thread with fake synthesizers. Also the Change sound
button of the mixer strips."""
from __future__ import annotations

import multiprocessing
import os
import shutil
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from test_live_voices import QuietOutput, StubSynth
from test_midi_sounds_e2e import band_with_two_parts as band_with_two_parts
from test_midi_sounds_e2e import open_band_work, track_row
from test_mix_integration_e2e import click, open_tracks_panel, play
from test_multitrack_view import make_lane

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer.mixer_dock import MixerDock
from zapada.app.player.live_voices import LiveVoices
from zapada.app.settings import AppSettings
from zapada.app.work import work_listening, work_loader
from zapada.audio import part_audio
from zapada.audio.instrument_sounds import InstrumentSound, ResolvedSound, SoundChoice
from zapada.audio.live_voices import plan_midi_playback
from zapada.audio.live_voices_host import serve_voices
from zapada.audio.mix_state import TrackSource, part_term
from zapada.audio.soundfont import find_soundfont_file

RENDER_TIMEOUT_MS = 60000
BASS_SFZ = "bass/black-and-blue-basses/Bass.sfz"
GUITAR_SFZ = "guitar/shinyguitar/Guitar.sfz"
pytestmark = pytest.mark.skipif(find_soundfont_file() is None or not shutil.which("fluidsynth") is not None,
                                reason="no FluidSynth or General MIDI soundfont")


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


class FakeVoicesHost:
    """The voices process as a thread with stub synthesizers and a quiet output, started the way the app does."""

    def __init__(self, loader) -> None:
        self.loader = loader

    def __call__(self):
        app_end, host_end = multiprocessing.Pipe()
        thread = threading.Thread(target=serve_voices, args=(host_end, os.getppid(), self.loader, QuietOutput),
                                  daemon=True)
        thread.start()
        return app_end, thread.join


def sound_of(track_sfz: str) -> ResolvedSound:
    return ResolvedSound(InstrumentSound(0, sampled=track_sfz), Path(track_sfz))


@pytest.fixture
def live_window(qtbot, tmp_path, monkeypatch):
    """The main window with the live voices on: the host is a thread, both parts resolve to a sampled sound, and the
    CPU limit lets only one of them sound live."""
    loaded: list[str] = []

    def load(spec, _scratch):
        loaded.append(spec.sound.sound.sampled)
        return StubSynth()

    monkeypatch.setattr(work_listening, "resolve_part_sound",
                        lambda part: sound_of(BASS_SFZ if part.track == "bass" else GUITAR_SFZ))
    monkeypatch.setattr(work_listening, "plan_midi_playback",
                        lambda tracks, is_live_available, current_live, wanted: plan_midi_playback(
                            tracks, is_live_available, current_live, limit_percent=2.5, wanted=wanted))
    from zapada.app.work import work_view
    monkeypatch.setattr(work_view, "LiveVoices",
                        lambda clock, parent: LiveVoices(clock, parent, FakeVoicesHost(load), lambda: True))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window.work_view.live_voices.enable()
    window.loaded_sounds = loaded
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def test_a_cheap_track_switched_to_midi_sounds_live_at_once_without_rendering(qtbot, live_window, band_with_two_parts):
    open_band_work(qtbot, live_window, band_with_two_parts)
    controller = live_window.work_view.controller
    open_tracks_panel(live_window)
    play(qtbot, live_window)
    bass_row = track_row(live_window, "bass")

    click(bass_row.source_button)
    qtbot.waitUntil(lambda: controller.live_voices.is_voice_ready("bass"), timeout=10000)
    qtbot.waitUntil(lambda: not bass_row.loading_bar.isVisibleTo(bass_row), timeout=5000)
    # The cheapest voice (the guitar) was loaded ahead when the work opened; the bass, now wanted, takes its place.
    assert controller.live_tracks() == ("bass",) and live_window.loaded_sounds == [GUITAR_SFZ, BASS_SFZ]
    assert not live_window.work_view.part_renderer.is_busy()
    assert part_audio.current_renders(band_with_two_parts) == {}
    # The recording of the track is silenced and the voice plays in its place, with the lane's own gain.
    assert "bass" in controller._midi_tracks(controller._mix_state)
    assert part_term("bass") not in controller._mixer_gains()
    assert controller.is_part_midi_wanted() and controller.is_mix_sounding
    assert bass_row.sound_button.isVisibleTo(bass_row)

    # Back to its recording, the voice stays loaded and silent, ready for the next switch.
    click(bass_row.source_button)
    assert controller.live_tracks() == ("bass",) and "bass" not in controller._midi_tracks(controller._mix_state)
    assert controller.live_voices._levels["bass"][0] == 0.0 and not bass_row.loading_bar.isVisibleTo(bass_row)


def test_a_track_over_the_cpu_limit_is_rendered_and_shows_the_render_progress(qtbot, live_window, band_with_two_parts):
    open_band_work(qtbot, live_window, band_with_two_parts)
    controller = live_window.work_view.controller
    open_tracks_panel(live_window)
    play(qtbot, live_window)
    bass_row, guitar_row = track_row(live_window, "bass"), track_row(live_window, "guitar")

    click(bass_row.source_button)
    qtbot.waitUntil(lambda: controller.live_voices.is_voice_ready("bass"), timeout=10000)
    click(guitar_row.source_button)
    assert guitar_row.loading_bar.isVisibleTo(guitar_row)
    qtbot.waitUntil(lambda: controller.part_render_tracks() == ("guitar",), timeout=RENDER_TIMEOUT_MS)
    qtbot.waitUntil(lambda: not guitar_row.loading_bar.isVisibleTo(guitar_row), timeout=RENDER_TIMEOUT_MS)
    assert set(part_audio.current_renders(band_with_two_parts)) == {"guitar"}
    assert controller.live_tracks() == ("bass",)
    qtbot.waitUntil(lambda: part_term("guitar") in controller._mixer_gains(), timeout=10000)
    assert part_term("bass") not in controller._mixer_gains()


def test_a_voice_that_cannot_load_is_rendered_instead(qtbot, tmp_path, monkeypatch, band_with_two_parts):
    from zapada.errors import CodedError

    def broken(_spec, _scratch):
        raise CodedError("live-piano-sfz-missing")

    monkeypatch.setattr(work_listening, "resolve_part_sound", lambda part: sound_of(BASS_SFZ))
    from zapada.app.work import work_view
    monkeypatch.setattr(work_view, "LiveVoices",
                        lambda clock, parent: LiveVoices(clock, parent, FakeVoicesHost(broken), lambda: True))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window.work_view.live_voices.enable()
    try:
        open_band_work(qtbot, window, band_with_two_parts)
        controller = window.work_view.controller
        open_tracks_panel(window)
        click(track_row(window, "bass").source_button)
        qtbot.waitUntil(lambda: controller.part_render_tracks() == ("bass",), timeout=RENDER_TIMEOUT_MS)
        assert controller.live_tracks() == ()
        qtbot.waitUntil(lambda: part_term("bass") in controller._mixer_gains(), timeout=10000)
    finally:
        window.work_view.mix.popover.hide()
        window.work_view.shutdown()


def test_the_change_sound_button_of_a_mixer_strip_shows_with_midi_and_picks_a_sound(qtbot):
    dock = MixerDock()
    qtbot.addWidget(dock)
    dock.resize(900, 500)
    dock.set_lanes([make_lane("bass")])
    dock.set_sound_choices(lambda track: [SoundChoice("harp", "Concert harp")], lambda track: "")
    dock.show()
    strip = dock.strips["bass"]
    assert not strip.sound_button.isVisibleTo(strip)
    dock.set_lane_mix("bass", False, False, 100.0, 0, False, source=TrackSource.MIDI)
    assert strip.sound_button.isVisibleTo(strip)

    picked = []
    dock.sound_requested.connect(lambda track, sound: picked.append((track, sound)))
    click(strip.sound_button)
    menu = dock.sound_menu
    assert menu is not None and menu.isVisible()
    assert [action.text() for action in menu.actions() if action.text()] == ["Its own sound", "Harp"]
    harp = next(action for action in menu.actions() if action.text() == "Harp")
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(harp).center() + QPoint(0, 0))
    assert picked == [("bass", "harp")]

    dock.set_lane_mix("bass", False, False, 100.0, 0, False, source=TrackSource.ORIGINAL)
    assert not strip.sound_button.isVisibleTo(strip)


def test_exports_and_optimize_use_the_render_of_a_live_track_not_its_recording(qtbot, live_window,
                                                                              band_with_two_parts):
    open_band_work(qtbot, live_window, band_with_two_parts)
    work_view = live_window.work_view
    controller = work_view.controller
    open_tracks_panel(live_window)
    play(qtbot, live_window)
    click(track_row(live_window, "bass").source_button)
    qtbot.waitUntil(lambda: controller.live_voices.is_voice_ready("bass"), timeout=10000)

    gains = controller.current_playback_mix()[0]
    assert part_term("bass") in gains and gains.get("bass", 0.0) == 0.0
    assert controller.live_tracks_without_render() == ("bass",)
    assert part_audio.current_renders(band_with_two_parts) == {}

    # The audio export waits for the render of what is heard and then opens with the render in its mix.
    work_view.open_audio_export_dialog()
    assert work_view.audio_export_dialog is None
    qtbot.waitUntil(lambda: work_view.audio_export_dialog is not None, timeout=RENDER_TIMEOUT_MS)
    assert set(part_audio.current_renders(band_with_two_parts)) == {"bass"}
    assert controller.live_tracks_without_render() == ()
    assert part_term("bass") in work_view.audio_export_dialog.context.gains
    work_view.audio_export_dialog.close()


def test_the_live_voices_follow_the_fine_tuning_of_the_work(qtbot, live_window, band_with_two_parts):
    open_band_work(qtbot, live_window, band_with_two_parts)
    controller = live_window.work_view.controller
    sent = []
    voices = controller.live_voices
    forward = voices._send
    voices._send = lambda message: (sent.append(message), forward(message))[1]
    controller.set_fine_tuning(20, 440)
    assert ("tuning", pytest.approx(0.2)) in sent
    controller.set_fine_tuning(0, 442)
    assert any(message[0] == "tuning" and message[1] == pytest.approx(controller.pitch_shift_semitones
                                                                       - controller.transpose_semitones)
               for message in sent[1:])


def test_the_live_piano_follows_the_fine_tuning_of_the_work(qtbot, live_window, band_with_two_parts):
    open_band_work(qtbot, live_window, band_with_two_parts)
    controller = live_window.work_view.controller
    piano = controller.live_piano
    sent = []
    piano._send = sent.append
    controller.set_fine_tuning(20, 440)
    assert ("tuning", pytest.approx(0.2)) in sent
    assert piano.fine_semitones == pytest.approx(0.2)


def test_the_change_sound_button_of_a_strip_shows_the_current_sound_elided_to_the_strip(qtbot):
    dock = MixerDock()
    qtbot.addWidget(dock)
    dock.resize(900, 500)
    dock.set_lanes([make_lane("bass")])
    current = [""]
    long_harp = SoundChoice("no-catalog-harp", "Concert harp of the orchestra with a long name")
    dock.set_sound_choices(lambda track: [long_harp],
                           lambda track: current[0])
    dock.show()
    strip = dock.strips["bass"]
    dock.set_lane_mix("bass", False, False, 100.0, 0, False, source=TrackSource.MIDI)
    assert strip.sound_button.text().startswith("Conc")  # the strip is narrow: how much of the name fits is the font's
    dock.set_sound_choices(lambda track: [], lambda track: "")
    dock.set_lane_mix("bass", False, False, 100.0, 0, False, source=TrackSource.MIDI)
    assert strip.sound_button.text().startswith("Default")
    dock.set_sound_choices(lambda track: [long_harp],
                           lambda track: current[0])
    current[0] = "no-catalog-harp"
    dock.set_lane_mix("bass", False, False, 100.0, 0, False, source=TrackSource.MIDI)
    text = strip.sound_button.text()
    assert text.startswith("Conc") and "long name" not in text and "…" in text and text.endswith("▾")
    assert "Concert harp of the orchestra with a long name" in strip.sound_button.toolTip()
    assert strip.sound_button.width() <= dock.width()
