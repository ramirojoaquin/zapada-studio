"""Live piano: the scheduler (with a fake synthesizer and clock), the real sfizz library (if installed) and the gains of
each listening mode."""
from __future__ import annotations

import numpy as np
import pytest

from zapada.audio.live_piano import BLOCK_FRAMES, SAMPLE_RATE, LivePianoEngine, build_piano_events, wrap_into_loop
from zapada.audio.playback_clock import ClockState
from zapada.audio.sfizz_library import ALL_SOUND_OFF_CONTROLLER, SUSTAIN_CONTROLLER


def render_offline(engine: LivePianoEngine, clock, seconds: float, start_stamp: float = 0.0) -> np.ndarray:
    """Renders `seconds` of real time through the same path as the audio thread, block by block, with the clock
    running from `start_stamp`."""
    frames = round(seconds * engine.sample_rate)
    output = np.zeros((frames, 2), dtype=np.float32)
    block = engine.max_block_frames
    for first in range(0, frames, block):
        engine.render(output[first:first + block], start_stamp + first / engine.sample_rate)
    return output


class FakeSynth:
    """Records each message with its absolute sample (block x size + offset) and fills the block with `level`."""

    def __init__(self, level: float = 0.0) -> None:
        self.messages: list[tuple[str, int, int, int]] = []
        self.level = level
        self.rendered_frames = 0

    def send_note_on(self, delay: int, note: int, velocity: int) -> None:
        self.messages.append(("on", self.rendered_frames + delay, note, velocity))

    def send_note_off(self, delay: int, note: int) -> None:
        self.messages.append(("off", self.rendered_frames + delay, note, 0))

    def send_cc(self, delay: int, controller: int, value: int) -> None:
        self.messages.append(("cc", self.rendered_frames + delay, controller, value))

    def send_pitch_wheel(self, delay: int, value: int) -> None:
        self.messages.append(("bend", self.rendered_frames + delay, value, 0))

    def render_block(self, channels, frames: int) -> None:
        for channel in range(2):
            np.ctypeslib.as_array(channels[channel], shape=(frames,))[:] = self.level
        self.rendered_frames += frames

    def of_kind(self, kind: str) -> list[tuple[str, int, int, int]]:
        return [message for message in self.messages if message[0] == kind]


class FakeClock:
    """Clock that advances with the monotonic time from instant 0, like the app's after play."""

    def __init__(self, speed: float = 1.0, position: float = 0.0, duration: float = 0.0) -> None:
        self.duration = duration
        self._state = ClockState(position, 0.0, speed, True)

    def state(self) -> ClockState:
        return self._state

    def set(self, position: float, stamp: float, speed: float | None = None, is_playing: bool = True) -> None:
        self._state = ClockState(position, stamp, self._state.speed if speed is None else speed, is_playing)


def make_events(notes, pedal=()):
    starts = np.array([note[0] for note in notes], dtype=np.float64)
    ends = np.array([note[1] for note in notes], dtype=np.float64)
    pitches = np.array([note[2] for note in notes], dtype=np.int16)
    velocities = np.array([note[3] if len(note) > 3 else 64 for note in notes], dtype=np.int16)
    return build_piano_events(starts, ends, pitches, velocities, [{"start": a, "end": b} for a, b in pedal])


def make_engine(notes, speed=1.0, pedal=(), level=0.0, duration=0.0):
    synth, clock = FakeSynth(level), FakeClock(speed, duration=duration)
    engine = LivePianoEngine(synth, clock)
    engine.post_events(make_events(notes, pedal))
    engine.post_gain(1.0)
    return engine, synth, clock


def render_blocks(engine, first_block: int, count: int) -> np.ndarray:
    output = np.zeros((count * BLOCK_FRAMES, 2), dtype=np.float32)
    for block in range(count):
        frames = output[block * BLOCK_FRAMES:(block + 1) * BLOCK_FRAMES]
        engine.render(frames, (first_block + block) * BLOCK_FRAMES / SAMPLE_RATE)
    return output


@pytest.mark.parametrize("speed", [1.0, 0.5, 1.5])
def test_each_note_sounds_at_its_sample_at_the_clock_speed(speed):
    engine, synth, clock = make_engine([(0.5, 0.9, 60), (1.25, 1.5, 64)], speed)
    render_offline(engine, clock, 1.6 / speed + 0.1)
    onsets = [(message[1], message[2]) for message in synth.of_kind("on")]
    offsets = [(message[1], message[2]) for message in synth.of_kind("off")]
    assert [note for _, note in onsets] == [60, 64]
    for (sample, _), song_time in zip(onsets, (0.5, 1.25), strict=True):
        assert abs(sample - song_time / speed * SAMPLE_RATE) <= 1
    for (sample, _), song_time in zip(offsets, (0.9, 1.5), strict=True):
        assert abs(sample - song_time / speed * SAMPLE_RATE) <= 1


def test_a_speed_change_midway_neither_repeats_nor_skips_notes():
    engine, synth, clock = make_engine([(time, time + 0.1, 60 + index) for index, time in
                                        enumerate(np.arange(0.1, 3.0, 0.2))])
    render_blocks(engine, 0, 200)
    stamp = 200 * BLOCK_FRAMES / SAMPLE_RATE
    clock.set(clock.state().position(stamp), stamp, speed=0.5)
    render_blocks(engine, 200, 700)
    notes = [message[2] for message in synth.of_kind("on")]
    assert notes == sorted(set(notes)) and len(notes) == 15
    assert not [message for message in synth.of_kind("cc") if message[2] == ALL_SOUND_OFF_CONTROLLER and message[1] > 0]


def test_a_seek_cuts_the_sound_and_goes_on_from_the_new_position():
    engine, synth, clock = make_engine([(0.2, 0.3, 60), (2.0, 2.1, 72)])
    render_blocks(engine, 0, 60)
    synth.messages.clear()
    stamp = 60 * BLOCK_FRAMES / SAMPLE_RATE
    clock.set(1.95, stamp)
    render_blocks(engine, 60, 40)
    assert ("cc", 60 * BLOCK_FRAMES, ALL_SOUND_OFF_CONTROLLER, 0) in synth.messages
    assert [message[2] for message in synth.of_kind("on")] == [72]
    assert abs(synth.of_kind("on")[0][1] - (60 * BLOCK_FRAMES + 0.05 * SAMPLE_RATE)) <= 1


def test_on_play_the_anchor_note_sounds_even_though_the_block_is_heard_one_latency_later():
    synth, clock = FakeSynth(), FakeClock(position=1.0)
    engine = LivePianoEngine(synth, clock)
    engine.post_events(make_events([(1.0, 1.2, 60), (1.01, 1.2, 64)]))
    engine.render(np.zeros((BLOCK_FRAMES, 2), dtype=np.float32), 0.02)
    assert [(message[1], message[2]) for message in synth.of_kind("on")] == [(0, 60), (0, 64)]


def test_going_back_plays_again_what_already_sounded():
    engine, synth, clock = make_engine([(0.2, 0.3, 60)])
    render_blocks(engine, 0, 60)
    stamp = 60 * BLOCK_FRAMES / SAMPLE_RATE
    clock.set(0.0, stamp)
    render_blocks(engine, 60, 60)
    assert [message[2] for message in synth.of_kind("on")] == [60, 60]


def test_the_loop_goes_back_to_a_inside_the_block_without_losing_the_first_note():
    engine, synth, clock = make_engine([(0.5, 0.6, 60), (1.45, 1.6, 62)])
    engine.post_loop((0.5, 1.5))
    render_offline(engine, clock, 3.2)
    onsets = synth.of_kind("on")
    assert [message[2] for message in onsets] == [60, 62, 60, 62, 60]
    loop_starts = [message[1] for message in onsets if message[2] == 60]
    for turn, sample in enumerate(loop_starts):
        assert abs(sample - (0.5 + turn * 1.0) * SAMPLE_RATE) <= 1
    cuts = [message[1] for message in synth.of_kind("cc") if message[2] == ALL_SOUND_OFF_CONTROLLER]
    assert any(abs(cut - 1.5 * SAMPLE_RATE) <= 1 for cut in cuts)


def test_wrap_into_loop_brings_the_position_inside_the_loop():
    assert wrap_into_loop(2.7, (1.0, 2.0)) == pytest.approx(1.7)
    assert wrap_into_loop(0.5, (1.0, 2.0)) == 0.5
    assert wrap_into_loop(3.0, None) == 3.0


def test_pause_releases_the_notes_and_the_pedal():
    engine, synth, clock = make_engine([(0.1, 5.0, 60)], pedal=[(0.0, 5.0)])
    render_blocks(engine, 0, 40)
    assert ("cc", 0, SUSTAIN_CONTROLLER, 127) in synth.messages
    stamp = 40 * BLOCK_FRAMES / SAMPLE_RATE
    clock.set(clock.state().position(stamp), stamp, is_playing=False)
    synth.messages.clear()
    render_blocks(engine, 40, 5)
    assert synth.messages == [("off", 40 * BLOCK_FRAMES, 60, 0), ("cc", 40 * BLOCK_FRAMES, SUSTAIN_CONTROLLER, 0)]


def test_the_pedal_goes_down_and_up_at_its_sample():
    engine, synth, clock = make_engine([(0.1, 0.2, 60)], pedal=[(0.5, 1.0)])
    render_offline(engine, clock, 1.2)
    pedal = [(message[1], message[3]) for message in synth.of_kind("cc") if message[2] == SUSTAIN_CONTROLLER]
    assert len(pedal) == 2
    assert abs(pedal[0][0] - 0.5 * SAMPLE_RATE) <= 1 and pedal[0][1] == 127
    assert abs(pedal[1][0] - 1.0 * SAMPLE_RATE) <= 1 and pedal[1][1] == 0


def test_transposing_releases_the_sent_note_and_shifts_the_next_ones():
    engine, synth, _clock = make_engine([(0.1, 1.0, 60), (0.5, 0.6, 67)])
    render_blocks(engine, 0, 20)
    engine.post_transpose(2)
    render_blocks(engine, 20, 100)
    assert ("off", 20 * BLOCK_FRAMES, 60, 0) in synth.messages
    assert [message[2] for message in synth.of_kind("on")] == [60, 69]


def test_the_gain_ramps_in_and_never_goes_above_one():
    engine, _, _ = make_engine([(0.1, 0.2, 60)], level=0.5)
    engine.post_gain(0.0)
    silent = render_blocks(engine, 0, 1)
    assert not silent.any()
    engine.post_gain(4.0)
    ramp = render_blocks(engine, 1, 2)
    assert 0.0 < ramp[0, 0] < ramp[BLOCK_FRAMES - 1, 0] <= 1.0
    assert ramp.max() == 1.0


def test_without_events_it_plays_nothing():
    synth, clock = FakeSynth(), FakeClock()
    engine = LivePianoEngine(synth, clock)
    render_offline(engine, clock, 0.5)
    assert synth.of_kind("on") == []


def test_the_bends_of_a_glide_play_at_their_samples_and_a_jump_resumes_at_the_bend_in_force():
    synth, clock = FakeSynth(), FakeClock()
    engine = LivePianoEngine(synth, clock)
    bends = (np.array([0.5, 0.6, 0.7, 1.0]), np.array([0, 2000, 4000, 0]))
    engine.post_events(build_piano_events(np.array([0.0, 0.7]), np.array([0.7, 1.5]), np.array([60, 65]),
                                          np.array([80, 80]), [], bends))
    engine.post_gain(1.0)
    render_offline(engine, clock, 1.2)
    assert [(message[2], round(message[1] / SAMPLE_RATE, 2)) for message in synth.of_kind("bend")] == [
        (2000, 0.6), (4000, 0.7), (0, 1.0)]
    on_65 = next(index for index, message in enumerate(synth.messages) if message[:1] == ("on",) and message[2] == 65)
    assert synth.messages[on_65 - 1][0] == "bend"
    stamp = 1.2
    clock.set(0.65, stamp)
    render_offline(engine, clock, 0.02, stamp)
    assert synth.of_kind("bend")[-1][2] == 2000


# Real synthesizer: libsfizz and the open piano installed by zapada-studio install-piano-sound.

def real_synth():
    from zapada.audio.live_piano_host import load_sfizz_synth
    from zapada.audio.sfizz_library import find_libsfizz
    from zapada.audio.soundfont import find_piano_sfz

    if find_libsfizz() is None or find_piano_sfz() is None:
        pytest.skip("needs libsfizz and the open piano (zapada-studio install-piano-sound)")
    return load_sfizz_synth()


@pytest.fixture(scope="module")
def sfizz_synth():
    synth = real_synth()
    yield synth
    synth.close()


def detect_onsets(audio: np.ndarray, window: int = 240) -> list[float]:
    """Attacks: 5 ms windows whose energy jumps to more than 8 times the previous one and above the noise."""
    mono = audio.mean(axis=1)
    count = len(mono) // window
    energy = (mono[:count * window].reshape(count, window) ** 2).mean(axis=1)
    floor = energy.max() * 1e-4
    onsets = []
    for index in range(1, count):
        is_attack = energy[index] > floor and energy[index] > 8 * energy[index - 1] + 1e-12
        if is_attack and (not onsets or index * window / SAMPLE_RATE - onsets[-1] > 0.1):
            onsets.append(index * window / SAMPLE_RATE)
    return onsets


def dominant_frequency(audio: np.ndarray) -> float:
    mono = audio.mean(axis=1) * np.hanning(len(audio))
    spectrum = np.abs(np.fft.rfft(mono))
    return float(np.fft.rfftfreq(len(mono), 1 / SAMPLE_RATE)[spectrum.argmax()])


@pytest.mark.parametrize("speed", [1.0, 0.5])
def test_sfizz_plays_the_notes_on_time_and_without_changing_the_pitch(sfizz_synth, speed):
    clock = FakeClock(speed)
    engine = LivePianoEngine(sfizz_synth, clock)
    engine.post_events(make_events([(0.5, 0.7, 69, 90), (1.5, 1.7, 69, 90), (2.5, 2.7, 69, 90)]))
    engine.post_gain(1.0)
    audio = render_offline(engine, clock, 2.8 / speed)
    onsets = detect_onsets(audio)
    assert len(onsets) == 3
    for onset, song_time in zip(onsets, (0.5, 1.5, 2.5), strict=True):
        assert abs(onset - song_time / speed) <= 0.015
    first = int(onsets[0] * SAMPLE_RATE)
    frequency = dominant_frequency(audio[first:first + SAMPLE_RATE // 4])
    assert abs(frequency - 440.0) < 440.0 * 0.02


def test_a_missing_library_gives_an_error_with_a_code(tmp_path):
    from zapada.audio.sfizz_library import load_library
    from zapada.errors import CodedError

    with pytest.raises(CodedError) as raised:
        load_library(tmp_path / "libsfizz.so.1")
    assert raised.value.info.code == "live-piano-library-unloadable"


# Gains of each mode.

def test_the_gains_of_each_listening_mode():
    from zapada.app.player.listening import ListeningMode, listening_gains, live_piano_amplitude, mpv_volume

    assert listening_gains(ListeningMode.ORIGINAL, True) == (1.0, 0.0)
    assert listening_gains(ListeningMode.TRANSCRIPTION, True) == (0.0, 1.0)
    for mode in ListeningMode:
        assert listening_gains(mode, False) == (0.0, 1.0)
    assert mpv_volume(80, 0.125) == pytest.approx(40.0)
    assert live_piano_amplitude(50, 1.0) == pytest.approx(0.125 * live_piano_amplitude(100, 1.0))
