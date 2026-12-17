"""Live voices without Qt: the planner that picks live or render by CPU cost, the events of a voice, the sum of the
voices with their pan, and the host that loads them one by one."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from zapada.audio.instrument_sounds import (
    NAKED_DRUMS,
    PIANO_SAMPLED_SOUND,
    InstrumentSound,
    ResolvedSound,
    with_bend_range,
)
from zapada.audio.live_piano import EVENT_BEND, LivePianoEngine
from zapada.audio.live_voices import (
    LIVE_LIMIT_PERCENT,
    UNMEASURED_VOICE_GAIN,
    LiveVoicesEngine,
    PlanTrack,
    PlaybackPath,
    VoiceNotes,
    VoiceSpec,
    build_voice_events,
    pan_gains,
    plan_midi_playback,
    read_voice_notes,
    voice_cost_percent,
)
from zapada.audio.live_voices_host import LOADING_WORKERS, VoicesHost
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import ClockState, PlaybackClock
from zapada.audio.sfizz_library import FLOAT_POINTER, SfizzSynth, find_libsfizz, load_library
from zapada.errors import CodedError

BASS = "bass/black-and-blue-basses/Bass.sfz"
GUITAR = "guitar/shinyguitar/Guitar.sfz"
HARP = "harp/Concert Harp/Harp.sfz"
SYNTH = "synths/caveman-cosmonaut/Synth.sfz"
TIMPANI = "drums/Timpani.sfz"
STRINGS = "strings/vsco/Violin.sfz"


def plan(tracks: list[PlanTrack], **options) -> dict[str, PlaybackPath]:
    return plan_midi_playback(tracks, options.pop("is_live_available", True), **options)


def test_cheap_tracks_sound_live_and_the_synthesizer_and_timpani_are_always_rendered():
    result = plan([PlanTrack("bass", BASS), PlanTrack("guitar", GUITAR), PlanTrack("synth", SYNTH),
                   PlanTrack("timpani", TIMPANI)])
    assert result == {"bass": PlaybackPath.LIVE, "guitar": PlaybackPath.LIVE, "synth": PlaybackPath.RENDER,
                      "timpani": PlaybackPath.RENDER}


def test_without_the_host_or_a_sampled_sound_or_with_an_equalizer_everything_is_rendered():
    assert set(plan([PlanTrack("bass", BASS)], is_live_available=False).values()) == {PlaybackPath.RENDER}
    assert plan([PlanTrack("fm", "")]) == {"fm": PlaybackPath.RENDER}
    assert plan([PlanTrack("bass", BASS, is_plain=False)]) == {"bass": PlaybackPath.RENDER}


def test_over_the_limit_the_cheapest_stay_live_and_the_rest_are_rendered():
    harps = [PlanTrack(f"harp{index}", HARP) for index in range(6)]
    result = plan([*harps, PlanTrack("bass", BASS)])
    assert result["bass"] == PlaybackPath.LIVE
    live = [track for track, path in result.items() if path == PlaybackPath.LIVE]
    assert sum(voice_cost_percent(HARP) for track in live if track != "bass") + voice_cost_percent(BASS) \
        <= LIVE_LIMIT_PERCENT
    assert len(live) == 5 and list(result.values()).count(PlaybackPath.RENDER) == 2


def test_a_track_that_already_sounds_live_keeps_its_place_over_a_cheaper_one():
    tracks = [PlanTrack(f"harp{index}", HARP) for index in range(4)] + [PlanTrack("bass", BASS)]
    first = plan(tracks, limit_percent=57.0)
    assert first["bass"] == PlaybackPath.LIVE
    again = plan(tracks, current_live=("harp3",), limit_percent=57.0)
    assert again["harp3"] == PlaybackPath.LIVE


def test_unknown_sounds_cost_the_default_and_known_ones_their_measure():
    assert voice_cost_percent(STRINGS) == 4.0
    assert voice_cost_percent(HARP) == 14.1
    assert voice_cost_percent(PIANO_SAMPLED_SOUND) == 11.2
    assert voice_cost_percent(NAKED_DRUMS) == 4.8


def notes_of(pitches: list[int]) -> VoiceNotes:
    count = len(pitches)
    return VoiceNotes(np.arange(count, dtype=np.float64), np.arange(count, dtype=np.float64) + 0.5,
                      np.array(pitches, dtype=np.int16), np.full(count, 90, dtype=np.int16))


def test_a_voice_transposes_its_notes_and_a_percussion_does_not():
    pitched = build_voice_events(notes_of([60, 64]), InstrumentSound(0, sampled="x.sfz"), 2)
    drums = build_voice_events(notes_of([36, 38]), InstrumentSound(0, is_percussion=True, sampled="d.sfz"), 5)
    assert sorted(pitched.values[pitched.velocities > 0].tolist()) == [62, 66]
    assert sorted(drums.values[drums.velocities > 0].tolist()) == [36, 38]


def glide_notes() -> list[dict]:
    cents = [0, 100, 250, 400, 500]
    glide = {"start": 0.5, "end": 0.564, "from": 60, "to": 65, "step": 0.016, "cents": cents}
    return [{"pitch": 60, "start": 0.0, "end": 0.6, "velocity": 90, "glide": glide},
            {"pitch": 65, "start": 0.6, "end": 1.2, "velocity": 90}]


def test_a_voice_plays_the_pitch_bend_of_its_glides_whatever_the_transposition():
    notes = read_voice_notes(glide_notes(), [])
    # The glide ends before the note it arrives at: the bend holds its last pitch until the note it left ends.
    assert notes.bend_times.tolist() == [0.5, 0.516, 0.532, 0.548, 0.564, 0.564, 0.6]
    assert notes.bend_values.tolist() == [0, 683, 1707, 2731, 3413, 3413, 0]
    assert not notes.is_same(read_voice_notes([{**glide_notes()[0], "glide": None}, glide_notes()[1]], []))
    events = build_voice_events(notes, InstrumentSound(0, sampled="x.sfz"), 3)
    assert events.values[events.kinds == EVENT_BEND].tolist() == notes.bend_values.tolist()
    assert events.bend_at(0.54) == 1707 and events.bend_at(2.0) == 0
    drums = build_voice_events(notes, InstrumentSound(0, is_percussion=True, sampled="d.sfz"), 0)
    assert not (drums.kinds == EVENT_BEND).any()


@pytest.mark.skipif(find_libsfizz() is None, reason="needs libsfizz")
def test_sfizz_bends_a_staged_sfz_over_the_glides_range(tmp_path):
    sfz = tmp_path / "sine.sfz"
    sfz.write_text(with_bend_range("<region> sample=*sine bend_up=200 bend_down=-200\n"), encoding="utf-8")
    synth = SfizzSynth(load_library(find_libsfizz()), 48000, 512)
    try:
        synth.load(sfz)
        synth.send_note_on(0, 60, 100)
        synth.send_pitch_wheel(0, 8191)
        left, right = np.zeros(512, dtype=np.float32), np.zeros(512, dtype=np.float32)
        channels = (FLOAT_POINTER * 2)(left.ctypes.data_as(FLOAT_POINTER), right.ctypes.data_as(FLOAT_POINTER))
        blocks = []
        for _ in range(40):
            synth.render_block(channels, 512)
            blocks.append(left.copy())
    finally:
        synth.close()
    audio = np.concatenate(blocks)[8192:]
    spectrum = np.abs(np.fft.rfft(audio * np.hanning(len(audio)), n=1 << 18))
    assert np.argmax(spectrum) * 48000 / (1 << 18) == pytest.approx(523.25, rel=0.01)


def test_a_voice_fits_its_notes_to_the_sampled_range_and_drops_the_ones_outside_midi():
    sound = InstrumentSound(0, sampled="x.sfz", sampled_range=(48, 60))
    events = build_voice_events(notes_of([36, 72]), sound, 0)
    assert sorted(events.values[events.velocities > 0].tolist()) == [48, 60]
    assert len(build_voice_events(notes_of([120]), InstrumentSound(0, sampled="x.sfz"), 12)) == 0


def test_pan_is_a_balance_that_keeps_the_near_side_at_full_level():
    assert pan_gains(0.0) == (pytest.approx(1.0), 1.0) or pan_gains(0.0)[1] == 1.0
    left, right = pan_gains(-1.0)
    assert left == 1.0 and right == pytest.approx(0.0, abs=1e-9)
    left, right = pan_gains(1.0)
    assert right == 1.0 and left == pytest.approx(0.0, abs=1e-9)


class ConstantVoice:
    """A voice that renders a constant in both channels."""

    def __init__(self, level: float, frames: int = 256) -> None:
        self.level = level
        self.buffer = np.zeros((frames, 2), dtype=np.float32)
        self.left = self.right = 1.0
        self.is_resting = False
        self.renders = 0
        self.resumed = 0
        self.engine = SimpleNamespace(render=self.render, is_silent=lambda: self.level == 0.0, resume=self.resume)

    def render(self, output: np.ndarray, _heard_at: float) -> None:
        self.renders += 1
        output[:] = self.level

    def resume(self) -> None:
        self.resumed += 1


def test_a_silent_voice_is_not_rendered_and_resumes_at_the_clock_when_heard_again():
    engine = LiveVoicesEngine(PlaybackClock())
    heard, silent = ConstantVoice(0.25), ConstantVoice(0.0)
    engine.post_add("heard", heard)
    engine.post_add("silent", silent)
    output = np.zeros((256, 2), dtype=np.float32)
    engine.render(output, 0.0)
    assert np.allclose(output, 0.25) and heard.renders == 1 and silent.renders == 0 and silent.is_resting
    silent.level = 0.5
    engine.render(output, 0.0)
    assert np.allclose(output, 0.75) and silent.renders == 1 and silent.resumed == 1 and not silent.is_resting


def test_the_engine_of_a_voice_is_silent_only_once_its_gain_ramp_reached_zero():
    engine = LivePianoEngine(StubSynth(), PlaybackClock())
    assert engine.is_silent()
    engine.post_gain(0.5)
    assert not engine.is_silent()
    engine.render(np.zeros((256, 2), dtype=np.float32), 0.0)
    engine.post_gain(0.0)
    assert not engine.is_silent()
    engine.render(np.zeros((256, 2), dtype=np.float32), 0.0)
    assert engine.is_silent()


def test_the_engine_sums_the_voices_with_their_pan_and_removes_them():
    engine = LiveVoicesEngine(PlaybackClock())
    engine.post_add("a", ConstantVoice(0.25))
    engine.post_add("b", ConstantVoice(0.25))
    output = np.zeros((600, 2), dtype=np.float32)
    engine.render(output, 0.0)
    assert np.allclose(output, 0.5)
    engine.post_pan("b", -1.0)
    engine.render(output, 0.0)
    assert np.allclose(output[:, 0], 0.5) and np.allclose(output[:, 1], 0.25, atol=1e-6)
    engine.post_remove("a")
    engine.render(output, 0.0)
    assert np.allclose(output[:, 0], 0.25) and np.allclose(output[:, 1], 0.0, atol=1e-6)


def test_the_engine_clips_what_goes_over_full_scale():
    engine = LiveVoicesEngine(PlaybackClock())
    for name in "abc":
        engine.post_add(name, ConstantVoice(0.7))
    output = np.zeros((256, 2), dtype=np.float32)
    engine.render(output, 0.0)
    assert float(output.max()) == 1.0


class StubSynth:
    def __init__(self) -> None:
        self.notes_on: list[int] = []
        self.is_closed = False
        self.tuning_hz = 440.0

    def send_note_on(self, _delay: int, note: int, _velocity: int) -> None:
        self.notes_on.append(note)

    def send_note_off(self, _delay: int, _note: int) -> None:
        pass

    def send_cc(self, _delay: int, _controller: int, _value: int) -> None:
        pass

    def render_block(self, _channels, _frames: int) -> None:
        pass

    def set_tuning_frequency(self, hertz: float) -> None:
        self.tuning_hz = hertz

    def close(self) -> None:
        self.is_closed = True


class QuietOutput:
    def __init__(self, render, sample_rate: int, settings: OutputSettings) -> None:
        self.render = render
        self.settings = settings
        self.latency = 0.01
        self.scheduling = "normal"
        self.blocks = self.underflows = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


def wait_for_reply(host: VoicesHost) -> tuple:
    """The next reply of the host, as soon as it comes; the deadline only stops a test that would hang, and is wide so
    that a loaded machine never reaches it."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        reply = host.report(0.0)
        if reply is not None:
            return reply
        time.sleep(0.01)
    raise AssertionError("the host did not report")


def spec() -> VoiceSpec:
    return VoiceSpec(ResolvedSound(InstrumentSound(0, sampled="x.sfz"), Path("x.sfz")))


def test_the_voices_output_opens_on_the_chosen_device_and_reopens_when_it_changes():
    host = VoicesHost(lambda _spec, _scratch: StubSynth(), QuietOutput)
    host.handle(("output", "ALSA", "HDMI", 2048))
    assert host.handle(("open",))[0] == "opened"
    first = host.output
    assert first.settings == OutputSettings("ALSA", "HDMI", 2048)
    assert host.handle(("output", "ALSA", "HDMI", 2048)) is None and host.output is first
    assert host.handle(("output", "", "", 0))[0] == "opened"
    assert host.output is not first and host.output.settings == OutputSettings()
    host.handle(("close",))
    assert host.handle(("output", "ALSA", "HDMI", 512)) is None and host.output is None
    host.close()


def test_the_host_loads_a_voice_in_the_background_and_applies_what_the_app_sent_meanwhile():
    synths: list[StubSynth] = []

    def load(_spec: VoiceSpec, _scratch: Path) -> StubSynth:
        synths.append(StubSynth())
        return synths[-1]

    host = VoicesHost(load, QuietOutput)
    host.handle(("clock", ClockState(0.0, 0.0, 1.0, True), 10.0))
    host.handle(("voice", "bass", spec(), None))
    host.handle(("levels", "bass", 0.4, -0.5))
    reply = wait_for_reply(host)
    assert reply[:2] == ("voice_ready", "bass")
    settings = host._settings["bass"]
    assert settings.gain == 0.4 and settings.pan == -0.5 and settings.level == UNMEASURED_VOICE_GAIN
    assert host.handle(("open",))[0] == "opened"
    assert host.handle(("close",))[0] == "closed"
    host.handle(("remove", "bass"))
    host.report(0.0)
    assert synths[0].is_closed
    host.close()


def test_a_voice_removed_while_it_loads_is_closed_and_never_reported():
    release = []

    def load(_spec: VoiceSpec, _scratch: Path) -> StubSynth:
        while not release:
            time.sleep(0.01)
        return synth

    synth = StubSynth()
    host = VoicesHost(load, QuietOutput)
    host.handle(("voice", "bass", spec(), None))
    host.handle(("remove", "bass"))
    release.append(True)
    deadline = time.monotonic() + 5
    while not synth.is_closed and time.monotonic() < deadline:
        assert host.report(0.0) is None
        time.sleep(0.01)
    assert synth.is_closed
    host.close()


def test_the_host_loads_a_few_voices_at_once_and_the_wanted_ones_first():
    """Each load waits until the test lets it end, so which voice a loader takes next is decided by the host alone,
    never by how the threads happen to run."""
    loads = threading.Condition()
    started: list[str] = []
    released: set[str] = set()

    def load(voice_spec: VoiceSpec, _scratch: Path) -> StubSynth:
        name = voice_spec.sound.sound.sampled
        with loads:
            started.append(name)
            loads.notify_all()
            loads.wait_for(lambda: name in released)
        return StubSynth()

    def wait_started(count: int) -> list[str]:
        with loads:
            assert loads.wait_for(lambda: len(started) >= count, timeout=60)
            return list(started)

    def release(*names: str) -> None:
        with loads:
            released.update(names)
            loads.notify_all()

    host = VoicesHost(load, QuietOutput)
    for track in ("a", "b", "c", "d"):
        host.handle(("voice", track, VoiceSpec(ResolvedSound(InstrumentSound(0, sampled=track), Path(track))), None))
    first = wait_started(LOADING_WORKERS)
    # Only LOADING_WORKERS loaders run: the rest wait in the queue, in their order.
    assert sorted(first) == ["a", "b", "c", "d"][:LOADING_WORKERS]
    with host._pending_lock:
        assert host._loaders == LOADING_WORKERS
        assert [voice_id for voice_id, *_ in host._pending] == ["a", "b", "c", "d"][LOADING_WORKERS:]
    host.handle(("wanted", ("d",)))
    release(first[0])
    # The loader that is free takes the wanted voice before the older one.
    assert wait_started(LOADING_WORKERS + 1)[LOADING_WORKERS] == "d"
    release("a", "b", "c", "d")
    ready = {wait_for_reply(host)[1] for _ in range(4)}
    assert ready == {"a", "b", "c", "d"}
    host.close()


def test_a_voice_that_fails_to_load_is_reported_with_its_error():
    def broken(_spec: VoiceSpec, _scratch: Path):
        raise CodedError("live-piano-sfz-missing")

    host = VoicesHost(broken, QuietOutput)
    host.handle(("voice", "bass", spec(), None))
    reply = wait_for_reply(host)
    assert reply[0] == "voice_failed" and reply[1] == "bass" and reply[2].code == "live-piano-sfz-missing"
    host.close()


def test_the_host_rejects_unknown_orders():
    host = VoicesHost(lambda _spec, _scratch: StubSynth(), QuietOutput)
    with pytest.raises(ValueError):
        host.handle(("fly",))
    host.close()


def test_the_clock_tells_its_observers_besides_its_listener():
    clock = PlaybackClock()
    seen = []
    clock.observers.append(lambda state, duration: seen.append((state.is_playing, duration)))
    clock.duration = 30.0
    assert seen and seen[-1][1] == 30.0


class ConstantSynth(StubSynth):
    """A synthesizer that sounds a constant from the first note on, to measure levels without libsfizz."""

    def __init__(self, amplitude: float) -> None:
        super().__init__()
        self.amplitude = amplitude

    def render_block(self, channels, frames: int) -> None:
        for channel in range(2):
            np.ctypeslib.as_array(channels[channel], shape=(frames,))[:] = self.amplitude if self.notes_on else 0.0


def write_reference(path: Path, amplitude: float, seconds: float = 4.0) -> None:
    import soundfile

    samples = np.full((int(seconds * 44100), 2), amplitude, dtype=np.float32)
    soundfile.write(path, samples, 44100)


def test_a_voice_gets_the_gain_its_render_would_get(tmp_path, monkeypatch):
    from zapada.audio import live_voices_host, part_audio

    reference = tmp_path / "bass.wav"
    write_reference(reference, 0.05)
    monkeypatch.setattr(live_voices_host, "load_voice_synth", lambda _spec, _scratch, _block: ConstantSynth(0.01))
    voice_spec = VoiceSpec(spec().sound, str(reference))
    events = build_voice_events(notes_of([60]), voice_spec.sound.sound, 0)
    gain = live_voices_host.measure_voice_level(voice_spec, events, tmp_path)
    target_rms, frames = part_audio.reference_level(reference)
    sounded = np.zeros((frames, 2), dtype=np.float32)
    block = live_voices_host.ANALYSIS_BLOCK_FRAMES
    first = int(float(events.times[0]) * live_voices_host.SAMPLE_RATE) // block * block
    last = int((float(events.times[-1]) + live_voices_host.ANALYSIS_TAIL_SECONDS) * live_voices_host.SAMPLE_RATE)
    # The render is as long as the track's audio (44100 Hz here), the voice is measured at the host's rate.
    sounded[first * 44100 // live_voices_host.SAMPLE_RATE:last * 44100 // live_voices_host.SAMPLE_RATE] = 0.01
    rendered = part_audio.level_render(sounded, target_rms, frames)
    assert gain == pytest.approx(float(rendered[0, 0]) / 0.01, rel=0.02)


def test_the_level_gain_keeps_the_peak_under_the_limit():
    from zapada.audio import part_audio

    assert part_audio.level_gain(0.2, 0.9, 0.4) == pytest.approx(part_audio.PEAK_TARGET / 0.9)
    assert part_audio.level_gain(0.2, 0.3, 0.1) == pytest.approx(0.5)
    assert part_audio.level_gain(0.0, 0.0, 0.1) == 1.0


def test_the_host_sets_the_measured_level_on_the_voice_gain():
    host = VoicesHost(lambda _spec, _scratch: StubSynth(), QuietOutput,
                      lambda _spec, _events, _scratch: 3.0)
    host.handle(("clock", ClockState(0.0, 0.0, 1.0, True), 10.0))
    host.handle(("voice", "bass", spec(), None))
    host.handle(("levels", "bass", 0.5, 0.0))
    wait_for_reply(host)
    assert host._settings["bass"].level == 3.0
    host._voices["bass"].engine._apply_commands()
    assert host._voices["bass"].engine._target_gain == pytest.approx(0.5 * 3.0)
    host.close()


def test_the_fine_tuning_moves_the_a_of_the_pitched_voices_and_not_of_the_drums():
    from zapada.audio.live_voices import tuning_frequency

    assert tuning_frequency(0.0) == 440.0
    assert tuning_frequency(0.5) == pytest.approx(440.0 * 2 ** (0.5 / 12))
    synths: dict[str, StubSynth] = {}

    def load(voice_spec: VoiceSpec, _scratch: Path) -> StubSynth:
        synths["drums" if voice_spec.sound.sound.is_percussion else "bass"] = StubSynth()
        return synths["drums" if voice_spec.sound.sound.is_percussion else "bass"]

    host = VoicesHost(load, QuietOutput)
    host.handle(("clock", ClockState(0.0, 0.0, 1.0, True), 10.0))
    drums = VoiceSpec(ResolvedSound(InstrumentSound(0, is_percussion=True, sampled="d.sfz"), Path("d.sfz")))
    host.handle(("tuning", 0.25))
    host.handle(("voice", "bass", spec(), None))
    host.handle(("voice", "drums", drums, None))
    wait_for_reply(host)
    wait_for_reply(host)
    for voice in host._voices.values():
        voice.engine._apply_commands()
    assert synths["bass"].tuning_hz == pytest.approx(tuning_frequency(0.25))
    assert synths["drums"].tuning_hz == 440.0
    host.handle(("tuning", -0.5))
    host._voices["bass"].engine._apply_commands()
    assert synths["bass"].tuning_hz == pytest.approx(tuning_frequency(-0.5))
    host.close()
