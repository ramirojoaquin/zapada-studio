"""Live voices process: the synthesizers (one per track that plays its MIDI live), their scheduler and the audio
output run in their own process, apart from the interface and from the live piano, like the piano does
(zapada.audio.live_piano_host). Without Qt.

The app sends orders through a Pipe (tuples: clock, loop, tuning, voice, events, levels, wanted, remove, open,
close) and receives replies (voice_ready, voice_failed, opened, closed). The voices load in threads of this process, so
the ones that already sound do not wait for them: at most LOADING_WORKERS at once, the ones the app wants heard first
(`wanted`); what the app sends for a voice that is still loading is kept and applied when it is ready."""
from __future__ import annotations

import logging
import queue
import tempfile
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path

import numpy as np
import soundfile

from zapada.audio.audio_output import SAMPLE_RATE, SoundDeviceOutput, limit_realtime_cpu
from zapada.audio.host_loop import serve_connection
from zapada.audio.instrument_sounds import PIANO_SAMPLED_SOUND, stage_sfz
from zapada.audio.live_piano import BLOCK_FRAMES, EVENT_BEND, EVENT_NOTE_OFF, EVENT_NOTE_ON, PianoEvents
from zapada.audio.live_piano_host import PRELOAD_FRAMES, MirroredClock
from zapada.audio.live_voices import (
    LIVE_VOICE_POLYPHONY,
    LIVE_VOICE_RESAMPLING_QUALITY,
    UNMEASURED_VOICE_GAIN,
    LiveVoice,
    LiveVoicesEngine,
    VoiceSpec,
    tuning_frequency,
)
from zapada.audio.output_devices import OutputSettings
from zapada.audio.sfizz_library import FLOAT_POINTER, SUSTAIN_CONTROLLER, SfizzSynth, find_libsfizz, load_library
from zapada.errors import CodedError, ErrorInfo
from zapada.runtime.resource_budget import read_peak_resident_mb

logger = logging.getLogger(__name__)

# How long each turn of the loop waits for an order: also how soon a voice that finished loading is reported.
POLL_SECONDS = 0.05
# Voices loading at once. Each load measures the voice's level by rendering its whole part as fast as it can: one core
# and, for a moment, up to 1 GB (the bass of a 4-minute part, measured); the app preloads every voice of the work, so
# they go a few at a time, the ones the app wants heard first.
LOADING_WORKERS = 2


def load_voice_synth(spec: VoiceSpec, scratch: Path, block_frames: int = BLOCK_FRAMES) -> SfizzSynth:
    """The streaming synthesizer of a sound with its sfizz options and its controllers; raises CodedError if libsfizz or
    the SFZ is missing."""
    library_path = find_libsfizz()
    if library_path is None:
        raise CodedError("live-piano-library-missing")
    sound = spec.sound
    if sound.sfz is None:
        raise CodedError("live-piano-sfz-missing")
    sfz = sound.sfz if sound.sound.sampled == PIANO_SAMPLED_SOUND else stage_sfz(sound, scratch, is_ram_based=False)
    synth = SfizzSynth(load_library(library_path), SAMPLE_RATE, block_frames)
    synth.configure(sound.sound.polyphony or LIVE_VOICE_POLYPHONY, PRELOAD_FRAMES,
                    sound.sound.resampling_quality or LIVE_VOICE_RESAMPLING_QUALITY)
    synth.load(sfz)
    for controller, value in sound.sound.controllers:
        synth.send_cc(0, controller, value)
    return synth


# The analysis pass renders in bigger blocks than the live ones: it holds the interpreter for less time per second of
# sound and leaves the audio thread of the playing voices alone.
ANALYSIS_BLOCK_FRAMES = 4096
# The sound that rings after the last note, in seconds, when the track has no audio to measure it against.
ANALYSIS_TAIL_SECONDS = 2.0


def measure_voice_level(spec: VoiceSpec, events: PianoEvents | None, scratch: Path) -> float:
    """The gain that levels the voice like the render of its part is levelled (`part_audio.level_gain`): it renders
    all the events once with a synthesizer of its own, as fast as it goes, and matches the RMS to the track's audio
    without passing the peak limit. 1 if there is nothing to measure."""
    from zapada.audio import part_audio  # loads soundfile and mido: only a voice that is measured

    if events is None or not len(events):
        return 1.0
    reference = Path(spec.reference_audio) if spec.reference_audio else None
    target_rms, reference_frames = part_audio.reference_level(reference)
    limit = None
    if reference_frames is not None:
        # The render has the length of the track's audio, whatever the sample rate of the mix.
        limit = int(reference_frames / soundfile.info(str(reference)).samplerate * SAMPLE_RATE)
    synth = load_voice_synth(spec, scratch, ANALYSIS_BLOCK_FRAMES)
    try:
        energy, peak, rendered = render_energy(synth, events, limit)
    finally:
        synth.close()
    total = rendered if limit is None else limit
    if total <= 0 or energy <= 0.0:
        return 1.0
    return part_audio.level_gain((energy / (2.0 * total)) ** 0.5, peak, target_rms)


def render_energy(synth, events: PianoEvents, limit_frames: int | None) -> tuple[float, float, int]:
    """(sum of the squares of both channels, peak, frames rendered) of all the events played from 0, up to
    `limit_frames` (a render is cut at the length of its track's audio)."""
    frames_total = int((float(events.times[-1]) + ANALYSIS_TAIL_SECONDS) * SAMPLE_RATE)
    if limit_frames is not None:
        frames_total = min(frames_total, limit_frames)
    left = np.zeros(ANALYSIS_BLOCK_FRAMES, dtype=np.float32)
    right = np.zeros(ANALYSIS_BLOCK_FRAMES, dtype=np.float32)
    channels = (FLOAT_POINTER * 2)(left.ctypes.data_as(FLOAT_POINTER), right.ctypes.data_as(FLOAT_POINTER))
    energy, peak, cursor = 0.0, 0.0, 0
    for first in range(0, frames_total, ANALYSIS_BLOCK_FRAMES):
        count = min(ANALYSIS_BLOCK_FRAMES, frames_total - first)
        begin = int(np.searchsorted(events.times, first / SAMPLE_RATE, side="left"))
        stop = int(np.searchsorted(events.times, (first + count) / SAMPLE_RATE, side="left"))
        for index in range(begin, stop):
            offset = max(0, min(count - 1, int(float(events.times[index]) * SAMPLE_RATE) - first))
            kind, value = int(events.kinds[index]), int(events.values[index])
            if kind == EVENT_NOTE_ON:
                synth.send_note_on(offset, value, int(events.velocities[index]))
            elif kind == EVENT_NOTE_OFF:
                synth.send_note_off(offset, value)
            elif kind == EVENT_BEND:
                synth.send_pitch_wheel(offset, value)
            else:
                synth.send_cc(offset, SUSTAIN_CONTROLLER, value)
        synth.render_block(channels, count)
        energy += float(np.sum(np.square(left[:count], dtype=np.float64)) + np.sum(np.square(right[:count],
                                                                                        dtype=np.float64)))
        peak = max(peak, float(max(np.abs(left[:count]).max(), np.abs(right[:count]).max())))
        cursor += count
    return energy, peak, cursor


class VoiceSettings:
    """What the app sent for a voice: kept to apply it when the voice is loaded (and to apply the last one only)."""

    def __init__(self, is_percussion: bool = False) -> None:
        self.events: PianoEvents | None = None
        self.is_percussion = is_percussion
        self.gain = 0.0
        self.level = UNMEASURED_VOICE_GAIN
        self.pan = 0.0
        self.is_removed = False


class VoicesHost:
    """Applies the app's orders to the engine and the output; returns the reply of those that have one."""

    def __init__(self, synth_loader: Callable[[VoiceSpec, Path], object],
                 output_factory: Callable[..., SoundDeviceOutput],
                 level_meter: Callable[[VoiceSpec, PianoEvents | None, Path], float] | None = None) -> None:
        self.clock = MirroredClock()
        self.engine = LiveVoicesEngine(self.clock)
        self._synth_loader = synth_loader
        self._level_meter = level_meter
        self._tuning_hz = tuning_frequency(0.0)
        self._output_factory = output_factory
        self.output_settings = OutputSettings()
        self._scratch = tempfile.TemporaryDirectory(prefix="zapada-voices.")
        self._settings: dict[str, VoiceSettings] = {}
        # The voices handed to the audio thread, kept to send them their orders (the engine's own dictionary belongs to
        # the audio thread).
        self._voices: dict[str, LiveVoice] = {}
        # Voices taken out, whose synthesizer is closed once the audio thread has applied the order (or without output).
        self._retired: list[LiveVoice] = []
        self._loop: tuple[float, float] | None = None
        self._loaded: queue.Queue = queue.Queue()
        # The voices waiting for a loader (id, its settings, spec and events to measure its level with), the ones the
        # app wants heard now, and how many loaders run; shared with the loader threads.
        self._pending: list[tuple[str, VoiceSettings, VoiceSpec, PianoEvents | None]] = []
        self._wanted: frozenset[str] = frozenset()
        self._loaders = 0
        self._pending_lock = threading.Lock()
        self.output: SoundDeviceOutput | None = None

    def handle(self, command: tuple) -> tuple | None:
        name, *arguments = command
        if name == "clock":
            self.clock.adopt(*arguments)
        elif name == "loop":
            self._loop = arguments[0]
            for voice in self._voices.values():
                voice.engine.post_loop(self._loop)
        elif name == "voice":
            self._start_voice(*arguments)
        elif name == "tuning":
            self._set_tuning(*arguments)
        elif name == "events":
            self._set_events(*arguments)
        elif name == "levels":
            self._set_levels(*arguments)
        elif name == "wanted":
            with self._pending_lock:
                self._wanted = frozenset(arguments[0])
        elif name == "remove":
            self._remove_voice(*arguments)
        elif name == "output":
            return self._set_output(*arguments)
        elif name == "open":
            return self._open_output()
        elif name == "close":
            return self._close_output()
        else:
            raise ValueError(f"Unknown command for the live voices: {name}")
        return None

    def report(self, _now: float) -> tuple | None:
        """The reply of a voice that finished loading, if any (called on every turn of the loop)."""
        self._close_retired()
        try:
            voice_id, loaded_for, outcome, seconds, resident_bytes, level = self._loaded.get_nowait()
        except queue.Empty:
            return None
        settings = self._settings.get(voice_id)
        if settings is not loaded_for or settings.is_removed:
            self._close_synth(outcome)
            return None
        if isinstance(outcome, ErrorInfo):
            del self._settings[voice_id]
            return ("voice_failed", voice_id, outcome)
        voice = self.engine.create_voice(outcome)
        settings.level = level
        voice.engine.post_events(settings.events)
        voice.engine.post_gain(settings.gain * level)
        if not settings.is_percussion:
            voice.engine.post_tuning(self._tuning_hz)
        voice.engine.post_loop(self._loop)
        self._voices[voice_id] = voice
        self.engine.post_add(voice_id, voice)
        self.engine.post_pan(voice_id, settings.pan)
        return ("voice_ready", voice_id, seconds, resident_bytes)

    @staticmethod
    def _close_synth(outcome: object) -> None:
        if not isinstance(outcome, ErrorInfo):
            outcome.close()

    def _start_voice(self, voice_id: str, spec: VoiceSpec, level_events: PianoEvents | None) -> None:
        self._remove_voice(voice_id)
        settings = VoiceSettings(spec.sound.sound.is_percussion)
        self._settings[voice_id] = settings
        with self._pending_lock:
            self._pending.append((voice_id, settings, spec, level_events))
            if self._loaders >= LOADING_WORKERS:
                return
            self._loaders += 1
        threading.Thread(target=self._load_pending, name="voice-loader", daemon=True).start()

    def _next_pending(self) -> tuple[str, VoiceSettings, VoiceSpec, PianoEvents | None] | None:
        """The next voice to load, a wanted one first; None (and one loader less) when there is none."""
        with self._pending_lock:
            if not self._pending:
                self._loaders -= 1
                return None
            index = next((index for index, (voice_id, *_) in enumerate(self._pending) if voice_id in self._wanted), 0)
            return self._pending.pop(index)

    def _load_pending(self) -> None:
        """A loader thread: loads the waiting voices one after another until none is left."""
        while (pending := self._next_pending()) is not None:
            voice_id, settings, spec, level_events = pending
            if not settings.is_removed:
                self._load_voice(voice_id, settings, spec, level_events)

    def _measure_level(self, voice_id: str, spec: VoiceSpec, level_events: PianoEvents | None) -> float:
        """The gain that levels the voice like its render; the fixed one if it cannot be measured."""
        if self._level_meter is None:
            return UNMEASURED_VOICE_GAIN
        try:
            return self._level_meter(spec, level_events, Path(self._scratch.name))
        except (CodedError, OSError, RuntimeError) as error:
            logger.warning("The level of the live voice of %s could not be measured: %s", voice_id, error)
            return UNMEASURED_VOICE_GAIN

    def _load_voice(self, voice_id: str, settings: VoiceSettings, spec: VoiceSpec,
                    level_events: PianoEvents | None) -> None:
        began, before = time.perf_counter(), read_peak_resident_mb()
        level = UNMEASURED_VOICE_GAIN
        try:
            outcome = self._synth_loader(spec, Path(self._scratch.name))
            level = self._measure_level(voice_id, spec, level_events)
        except CodedError as error:
            outcome = error.info
        except Exception as error:
            logger.exception("The live voice of %s could not start", voice_id)
            outcome = ErrorInfo("live-piano-start-failed", detail=str(error) or type(error).__name__)
        self._loaded.put((voice_id, settings, outcome, time.perf_counter() - began,
                          (read_peak_resident_mb() - before) * float(1 << 20), level))

    def _set_events(self, voice_id: str, events: PianoEvents | None) -> None:
        settings = self._settings.get(voice_id)
        if settings is None:
            return
        settings.events = events
        if voice_id in self._voices:
            self._voices[voice_id].engine.post_events(events)

    def _set_levels(self, voice_id: str, gain: float, pan: float) -> None:
        settings = self._settings.get(voice_id)
        if settings is None:
            return
        settings.gain, settings.pan = gain, pan
        if voice_id in self._voices:
            self._voices[voice_id].engine.post_gain(gain * settings.level)
            self.engine.post_pan(voice_id, pan)

    def _set_tuning(self, fine_semitones: float) -> None:
        """The fine tuning moves the A4 of the pitched voices (the drums keep theirs, like the transposition)."""
        self._tuning_hz = tuning_frequency(fine_semitones)
        for voice_id, voice in self._voices.items():
            settings = self._settings.get(voice_id)
            if settings is not None and not settings.is_percussion:
                voice.engine.post_tuning(self._tuning_hz)

    def _remove_voice(self, voice_id: str) -> None:
        settings = self._settings.pop(voice_id, None)
        if settings is not None:
            settings.is_removed = True
        voice = self._voices.pop(voice_id, None)
        if voice is not None:
            self._retired.append(voice)
        self.engine.post_remove(voice_id)

    def _close_retired(self) -> None:
        """The audio thread has taken the removed voices out of its sum once its queue of orders is empty."""
        if self._retired and (self.output is None or not self.engine.commands):
            for voice in self._retired:
                voice.synth.close()
            self._retired.clear()

    def _open_output(self) -> tuple:
        if self.output is not None:
            return ("opened", self.output.latency, self.output.scheduling)
        output = self._output_factory(self.engine.render, SAMPLE_RATE, self.output_settings)
        try:
            output.start()
        except CodedError as error:
            return ("failed", error.info)
        self.output = output
        return ("opened", output.latency, output.scheduling)

    def _close_output(self) -> tuple:
        output, self.output = self.output, None
        if output is None:
            return ("closed", 0, 0)
        output.stop()
        return ("closed", output.blocks, output.underflows)

    def _set_output(self, host_api: str, device: str, buffer_frames: int) -> tuple | None:
        """Another driver, device or buffer (Settings > Audio): an open output is reopened with them; the engine keeps
        its position, since it follows the app's clock."""
        settings = OutputSettings(host_api, device, buffer_frames)
        if settings == self.output_settings:
            return None
        self.output_settings = settings
        if self.output is None:
            return None
        self._close_output()
        return self._open_output()

    def close(self) -> None:
        self._close_output()
        for voice in [*self._voices.values(), *self._retired]:
            voice.synth.close()
        self._scratch.cleanup()


def serve_voices(connection: Connection, parent_pid: int, synth_loader: Callable[[VoiceSpec, Path], object],
                 output_factory: Callable[..., SoundDeviceOutput],
                 level_meter: Callable[[VoiceSpec, PianoEvents | None, Path], float] | None = None) -> None:
    """Reports that it is ready (the voices load one by one later) and handles orders until "shutdown", the Pipe
    closing or the app's death. It runs in the voices process (and in a thread in the tests)."""
    host = VoicesHost(synth_loader, output_factory, level_meter)
    connection.send(("ready", 0.0, 0.0))
    try:
        serve_connection(connection, parent_pid, host.handle, process_name="live voices", poll_seconds=POLL_SECONDS,
                         report=host.report)
    finally:
        host.close()


def run_voices_process(connection: Connection, parent_pid: int) -> None:
    """Entry point of the voices process (multiprocessing "spawn")."""
    limit_realtime_cpu()
    serve_voices(connection, parent_pid, load_voice_synth, SoundDeviceOutput, measure_voice_level)
