"""Stress of the S on a work whose percussion DrumSep split into tracks of their own (the drums group with Hand drums,
Cowbell and Shakers), with real clicks on the Tracks panel rows, the lane headers and the listening selector: each
split track, the drums group and a pitched track, soloed in Original and in MIDI and with the track's own source on
MIDI; quick switches between solos, 2 solos, a change of listening mode while a solo is active, seeks and loops while
soloed, a solo whose MIDI voice is still loading and a solo on a track that also has a render on disk. Every
sequence repeats SEQUENCE_REPEATS times.

What is heard is read from what the audio processes were told last, not from the interface: the gain of each source
the mixer process was sent (`load`, `sources`, `gains`, `open` and `close`), the gain of each live voice the voices
process was sent and whether its output is open, and whether mpv is muted; a track whose MIDI sounds both from its
render and from its voice fails. The voices run in a thread with stub synthesizers, as in test_live_voices_e2e; a
voice can be held back to stand for one still loading."""
from __future__ import annotations

import numpy as np
import pytest
import soundfile
from PySide6.QtCore import QSettings
from pytestqt.exceptions import TimeoutError as WaitTimeoutError
from test_live_voices import StubSynth
from test_live_voices_e2e import FakeVoicesHost
from test_mix_integration_e2e import click, play
from test_part_midi_e2e import choose_listening
from test_solo_midi_e2e import MELODIES, fake_sound, make_band_work, open_work, ram_for_voices, solo_button

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.player.listening import ListeningMode
from zapada.app.player.live_voices import LiveVoices
from zapada.app.settings import AppSettings
from zapada.app.work import work_listening, work_loader
from zapada.audio import part_audio
from zapada.audio.live_voices import plan_midi_playback
from zapada.audio.mix_state import ORIGINAL_SOURCE, PART_TERM_SUFFIX
from zapada.audio.track_tree import find_node, read_work_tracks
from zapada.works.work import WorkPaths

SEQUENCE_REPEATS = 20
TIMEOUT_MS = 15000
GAIN_EPSILON = 1e-9
SPLIT_TRACKS = ("toms", "snare", "hi_hat")
SOLO_TRACKS = (*SPLIT_TRACKS, "drums", "bass")
MODES = {ListeningMode.ORIGINAL: "rec", ListeningMode.TRANSCRIPTION: "midi"}

pytestmark = pytest.mark.usefixtures("english")


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def english():
    install_language("en")
    yield
    install_language("en")


class HeldVoices(LiveVoices):
    """The live voices, with some of them held back: the app hears of them as still loading until `release`."""

    def __init__(self, *arguments) -> None:
        super().__init__(*arguments)
        self.held: set[str] = set()
        self._held_replies: list[tuple] = []

    def _on_voice_ready(self, track: str, seconds: float, resident_bytes: float) -> None:
        if track in self.held:
            self._held_replies.append((track, seconds, resident_bytes))
            return
        super()._on_voice_ready(track, seconds, resident_bytes)

    def release(self, track: str) -> None:
        self.held.discard(track)
        for reply in [reply for reply in self._held_replies if reply[0] == track]:
            self._held_replies.remove(reply)
            super()._on_voice_ready(*reply)


class AudioTaps:
    """The last orders each audio process got: the gains of the mixer sources, whether the mixer output is open, the
    gain of each live voice and whether the voices output is open."""

    def __init__(self, controller) -> None:
        self.controller = controller
        self.mixer_gains: dict[str, float] = {}
        self.is_mixer_open = False
        self.voice_gains: dict[str, float] = {}
        self.is_voices_open = False
        mixer_send, voices_send = controller.track_mixer.send, controller.live_voices._send

        def tap_mixer(*command) -> None:
            name, *arguments = command
            if name == "load":
                self.mixer_gains = dict(arguments[2])
            elif name == "sources":
                self.mixer_gains = dict(arguments[1])
            elif name == "gains":
                self.mixer_gains = dict(arguments[0])
            elif name in ("open", "close"):
                self.is_mixer_open = name == "open"
            mixer_send(*command)

        def tap_voices(command: tuple) -> None:
            name, *arguments = command
            if name == "levels":
                self.voice_gains[arguments[0]] = arguments[1]
            elif name in ("remove", "voice"):
                self.voice_gains.pop(arguments[0], None)
            elif name in ("open", "close"):
                self.is_voices_open = name == "open"
            voices_send(command)

        controller.track_mixer.send = tap_mixer
        controller.live_voices._send = tap_voices

    def doubled(self) -> set[str]:
        """The tracks whose MIDI sounds twice: its render in the mixer and its live voice."""
        if not (self.is_mixer_open and self.is_voices_open):
            return set()
        return {track for track, gain in self.voice_gains.items()
                if gain > GAIN_EPSILON and self.controller.live_voices.is_voice_ready(track)
                and self.mixer_gains.get(f"{track}{PART_TERM_SUFFIX}", 0.0) > GAIN_EPSILON}

    def heard(self) -> set[str]:
        """Every source sounding now: `original` (in the mixer or in mpv), `rec:<track>` for a recording and
        `midi:<track>` for the MIDI of a track, live or rendered."""
        controller = self.controller
        heard = set()
        if not self.is_mixer_open:
            return set() if controller.player.mute else {ORIGINAL_SOURCE}
        for name, gain in self.mixer_gains.items():
            if gain <= GAIN_EPSILON:
                continue
            if name == ORIGINAL_SOURCE:
                heard.add(ORIGINAL_SOURCE)
            elif name.endswith(PART_TERM_SUFFIX):
                heard.add(f"midi:{name.removesuffix(PART_TERM_SUFFIX)}")
            else:
                heard.add(f"rec:{name}")
        if self.is_voices_open:
            heard |= {f"midi:{track}" for track, gain in self.voice_gains.items()
                      if gain > GAIN_EPSILON and controller.live_voices.is_voice_ready(track)}
        return heard


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    monkeypatch.setattr(work_listening, "resolve_part_sound", fake_sound)
    monkeypatch.setattr(work_listening, "read_available_ram_mb", lambda: ram_for_voices(len(MELODIES) + 10))
    monkeypatch.setattr(work_listening, "plan_midi_playback",
                        lambda tracks, is_live_available, current_live, wanted: plan_midi_playback(
                            tracks, is_live_available, current_live, limit_percent=1000.0, wanted=wanted))
    from zapada.app.work import work_view
    monkeypatch.setattr(work_view, "LiveVoices", lambda clock, parent: HeldVoices(
        clock, parent, FakeVoicesHost(lambda _spec, _scratch: StubSynth()), lambda: True))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window.work_view.live_voices.enable()
    window.taps = AudioTaps(window.work_view.controller)
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


@pytest.fixture
def split_work(tmp_path):
    return make_band_work(tmp_path / "band", "split")


def open_playing(qtbot, window, root) -> None:
    open_work(qtbot, window, root)
    play(qtbot, window)
    qtbot.waitUntil(lambda: window.taps.is_mixer_open, timeout=TIMEOUT_MS)


def source_button(window, track: str):
    rows = window.work_view.mix.panel.rows
    node = find_node(read_work_tracks(window.work_view.paths.root).tree, track)
    for ancestor in node.ancestors:
        if ancestor in rows and not rows[ancestor].is_expanded():
            click(rows[ancestor].expand_button)
    return rows[track].source_button


def assert_heard(qtbot, window, expected: set[str], case: str) -> None:
    """What the audio processes play settles on `expected` (the voices answer from their own thread)."""
    try:
        qtbot.waitUntil(lambda: window.taps.heard() == expected, timeout=TIMEOUT_MS)
    except WaitTimeoutError as error:
        raise AssertionError(f"{case}: heard {sorted(window.taps.heard())}, expected {sorted(expected)}") from error
    assert not window.taps.doubled(), f"{case}: the MIDI of {sorted(window.taps.doubled())} sounds twice"


def assert_solo_shown(window, soloed: set[str]) -> None:
    state = window.work_view.controller.mix_state()
    for track in SOLO_TRACKS:
        assert state.settings(track).is_soloed == (track in soloed), track
        assert solo_button(window, track).isChecked() == (track in soloed), track


def listen(qtbot, window, mode: ListeningMode) -> set[str]:
    """Chooses the listening mode and returns what is heard once it settles (every voice was loaded ahead)."""
    choose_listening(qtbot, window.work_view.transport, mode)
    controller = window.work_view.controller
    qtbot.waitUntil(lambda: not controller.midi_loading_tracks(), timeout=TIMEOUT_MS)
    return window.taps.heard()


@pytest.mark.parametrize("mode", list(MODES), ids=[mode.value for mode in MODES])
def test_each_solo_plays_only_its_track_and_its_end_gives_back_what_played(qtbot, window, split_work, mode):
    open_playing(qtbot, window, split_work)
    whole = listen(qtbot, window, mode)
    prefix = MODES[mode]
    if mode == ListeningMode.ORIGINAL:
        assert whole == {ORIGINAL_SOURCE}
    else:
        assert {"midi:drums", "midi:bass"} <= whole and "rec:drums" not in whole
    for _ in range(SEQUENCE_REPEATS):
        for track in SOLO_TRACKS:
            click(solo_button(window, track))
            assert_heard(qtbot, window, {f"{prefix}:{track}"}, f"{mode.value} solo {track}")
            assert_solo_shown(window, {track})
            click(solo_button(window, track))
            assert_heard(qtbot, window, whole, f"{mode.value} end of the solo of {track}")
            assert_solo_shown(window, set())


def test_a_solo_with_the_track_s_own_source_on_midi_plays_its_midi(qtbot, window, split_work):
    open_playing(qtbot, window, split_work)
    for _ in range(SEQUENCE_REPEATS):
        for track in SOLO_TRACKS:
            click(source_button(window, track))
            with_midi = window.taps.heard()
            assert f"midi:{track}" in with_midi and f"rec:{track}" not in with_midi
            click(solo_button(window, track))
            assert_heard(qtbot, window, {f"midi:{track}"}, f"solo {track} as MIDI")
            click(solo_button(window, track))
            assert_heard(qtbot, window, with_midi, f"end of the solo of {track} as MIDI")
            click(source_button(window, track))
            assert_heard(qtbot, window, {ORIGINAL_SOURCE}, f"{track} back to its recording")


@pytest.mark.parametrize("mode", list(MODES), ids=[mode.value for mode in MODES])
def test_quick_switches_and_two_solos_play_exactly_the_soloed_tracks(qtbot, window, split_work, mode):
    open_playing(qtbot, window, split_work)
    whole = listen(qtbot, window, mode)
    prefix = MODES[mode]
    pairs = list(zip(SPLIT_TRACKS, SPLIT_TRACKS[1:] + SPLIT_TRACKS[:1], strict=True))
    for _ in range(SEQUENCE_REPEATS):
        for first, second in pairs:
            # Switch the solo from one track to the next without waiting for anything.
            click(solo_button(window, first))
            click(solo_button(window, first))
            click(solo_button(window, second))
            assert_heard(qtbot, window, {f"{prefix}:{second}"}, f"switch from {first} to {second}")
            assert_solo_shown(window, {second})
            click(solo_button(window, first))
            assert_heard(qtbot, window, {f"{prefix}:{first}", f"{prefix}:{second}"}, f"{first} and {second}")
            assert_solo_shown(window, {first, second})
            click(solo_button(window, second))
            assert_heard(qtbot, window, {f"{prefix}:{first}"}, f"{second} off, {first} on")
            click(solo_button(window, first))
            assert_heard(qtbot, window, whole, f"no solo after {first} and {second}")


def test_changing_the_listening_mode_keeps_the_solo_on_its_track(qtbot, window, split_work):
    open_playing(qtbot, window, split_work)
    for _ in range(SEQUENCE_REPEATS):
        for track in ("toms", "drums", "bass"):
            click(solo_button(window, track))
            assert_heard(qtbot, window, {f"rec:{track}"}, f"solo {track}")
            choose_listening(qtbot, window.work_view.transport, ListeningMode.TRANSCRIPTION)
            assert_heard(qtbot, window, {f"midi:{track}"}, f"solo {track}, then MIDI")
            choose_listening(qtbot, window.work_view.transport, ListeningMode.ORIGINAL)
            assert_heard(qtbot, window, {f"rec:{track}"}, f"solo {track}, back to Original")
            assert_solo_shown(window, {track})
            click(solo_button(window, track))
            assert_heard(qtbot, window, {ORIGINAL_SOURCE}, f"end of the solo of {track}")


@pytest.mark.parametrize("mode", list(MODES), ids=[mode.value for mode in MODES])
def test_seeks_and_loops_while_soloed_keep_only_the_soloed_track(qtbot, window, split_work, mode):
    open_playing(qtbot, window, split_work)
    listen(qtbot, window, mode)
    controller = window.work_view.controller
    expected = {f"{MODES[mode]}:toms"}
    click(solo_button(window, "toms"))
    for repeat in range(SEQUENCE_REPEATS):
        controller.seek(0.5 + (repeat % 4))
        assert_heard(qtbot, window, expected, "seek while soloed")
        controller.play_loop(1.0, 3.0)
        # The loop reaches the mixer and the voices through mpv's observer.
        qtbot.waitUntil(lambda: controller.live_voices._loop == (1.0, 3.0), timeout=TIMEOUT_MS)
        assert_heard(qtbot, window, expected, "loop while soloed")
        controller.clear_loop()
        qtbot.waitUntil(lambda: controller.live_voices._loop is None, timeout=TIMEOUT_MS)
        assert_heard(qtbot, window, expected, "loop cleared while soloed")
    assert controller.clock.is_playing


def test_a_solo_before_its_voice_loaded_plays_the_recording_until_the_midi_is_ready(qtbot, window, split_work):
    """Root cause: the drums' MIDI marked their recording as replaced even when it played track by track, so a soloed
    DrumSep track whose own voice was still loading went silent (its recording was muted with the drums')."""
    open_playing(qtbot, window, split_work)
    voices = window.work_view.controller.live_voices
    for _ in range(SEQUENCE_REPEATS):
        for track in SPLIT_TRACKS:
            voices.held.add(track)
            window.work_view.controller.attach_live_tracks({})
            window.work_view.refresh_part_renders()
            qtbot.waitUntil(lambda: voices.is_voice_ready("drums"), timeout=TIMEOUT_MS)
            choose_listening(qtbot, window.work_view.transport, ListeningMode.TRANSCRIPTION)
            click(solo_button(window, track))
            assert_heard(qtbot, window, {f"rec:{track}"}, f"solo {track} while its voice loads")
            voices.release(track)
            assert_heard(qtbot, window, {f"midi:{track}"}, f"solo {track} once its voice loaded")
            click(solo_button(window, track))
            choose_listening(qtbot, window.work_view.transport, ListeningMode.ORIGINAL)
            assert_heard(qtbot, window, {ORIGINAL_SOURCE}, f"end of the solo of {track}")


def drums_heard(window) -> set[str]:
    """What is heard of the drums: their recording or MIDI and those of their split tracks."""
    return {name for name in window.taps.heard() if name.split(":", 1)[-1] in ("drums", *SPLIT_TRACKS)}


def assert_drums_heard(qtbot, window, expected: set[str], case: str) -> None:
    try:
        qtbot.waitUntil(lambda: drums_heard(window) == expected, timeout=TIMEOUT_MS)
    except WaitTimeoutError as error:
        raise AssertionError(f"{case}: heard {sorted(window.taps.heard())}, expected {sorted(expected)}") from error


def test_the_drums_play_their_recording_until_their_whole_midi_is_ready(qtbot, window, split_work):
    """Root cause: a split track inside the drums' whole MIDI was muted from the recording although that MIDI was still
    loading, so the drums sounded with holes (the split tracks whose own voice had loaded went silent)."""
    open_playing(qtbot, window, split_work)
    controller = window.work_view.controller
    voices = controller.live_voices
    for _ in range(SEQUENCE_REPEATS):
        voices.held.add("drums")
        controller.attach_live_tracks({})
        window.work_view.refresh_part_renders()
        qtbot.waitUntil(lambda: all(voices.is_voice_ready(track) for track in SPLIT_TRACKS), timeout=TIMEOUT_MS)
        click(source_button(window, "drums"))
        # Nothing plays as MIDI yet, so the original recording sounds whole.
        assert_heard(qtbot, window, {ORIGINAL_SOURCE}, "drums as MIDI while their voice loads")
        voices.release("drums")
        assert_drums_heard(qtbot, window, {"midi:drums"}, "drums as MIDI once their voice loaded")
        click(solo_button(window, "toms"))
        assert_heard(qtbot, window, {"midi:toms"}, "a split track soloed inside the drums' MIDI")
        click(solo_button(window, "toms"))
        click(source_button(window, "drums"))
        assert_heard(qtbot, window, {ORIGINAL_SOURCE}, "drums back to their recording")


def test_a_track_rendered_for_an_export_plays_its_midi_once(qtbot, window, split_work, monkeypatch):
    """Root cause: the part renderer reports every render on disk, those an export or Optimize made for the tracks that
    play live too, so a soloed percussion track sounded twice in MIDI: its render in the mixer and its live voice."""
    monkeypatch.setattr(part_audio, "resolve_part_sound", fake_sound)
    paths = WorkPaths(split_work)
    for part in part_audio.list_note_parts(split_work):
        if part.track in ("toms", "drums"):
            rate = part_audio.mix_sample_rate(paths)
            path = part_audio.render_path(paths, part, part_audio.render_key(part, fake_sound(part), rate))
            path.parent.mkdir(parents=True, exist_ok=True)
            soundfile.write(str(path), np.full((2 * rate, 2), 0.1, dtype=np.float32), rate)
    open_playing(qtbot, window, split_work)
    listen(qtbot, window, ListeningMode.TRANSCRIPTION)
    for _ in range(SEQUENCE_REPEATS):
        for track in ("toms", "drums"):
            click(solo_button(window, track))
            assert_heard(qtbot, window, {f"midi:{track}"}, f"solo {track} with a render on disk")
            click(solo_button(window, track))
