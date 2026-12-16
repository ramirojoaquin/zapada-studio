"""Live piano process: the synthesizer, the scheduler and the audio output run in their own process, with their own GIL.
In the same process as the interface, the audio callback waited for the GIL behind Qt's repainting (up to 40 ms with
5.3 ms blocks) and emptied the buffer. Without Qt.

The app sends orders through a multiprocessing Pipe (tuples: clock state, events, transposition, loop, volume, open and
close the output) and receives replies (ready, failed, output opened or closed). The clock arrives as the app's same
immutable ClockState: it is in the system's monotonic time, which is the same in both processes, so the latency
compensation does not change. If the app dies, the process notices through the closed Pipe or through os.getppid()."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from multiprocessing.connection import Connection

from zapada.audio.audio_output import SoundDeviceOutput, limit_realtime_cpu
from zapada.audio.host_loop import serve_connection
from zapada.audio.live_piano import BLOCK_FRAMES, SAMPLE_RATE, LivePianoEngine
from zapada.audio.live_voices import tuning_frequency
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import ClockState
from zapada.audio.sfizz_library import SfizzSynth, find_libsfizz, load_library
from zapada.audio.soundfont import PIANO_POLYPHONY, PIANO_RESAMPLING_QUALITY, find_piano_sfz
from zapada.errors import CodedError, ErrorInfo
from zapada.runtime.resource_budget import read_peak_resident_mb

logger = logging.getLogger(__name__)

# Frames of each sample kept in memory (the rest is read from disk while it sounds): 8192 at 48 kHz is 170 ms, plenty
# for sfizz's reading thread to reach the next FLAC.
PRELOAD_FRAMES = 8192


def load_sfizz_synth() -> SfizzSynth:
    """Creates the synthesizer and loads the open piano; raises CodedError with the reason if something is missing."""
    library_path = find_libsfizz()
    if library_path is None:
        raise CodedError("live-piano-library-missing")
    sfz = find_piano_sfz()
    if sfz is None:
        raise CodedError("live-piano-sfz-missing")
    synth = SfizzSynth(load_library(library_path), SAMPLE_RATE, BLOCK_FRAMES)
    synth.configure(PIANO_POLYPHONY, PRELOAD_FRAMES, PIANO_RESAMPLING_QUALITY)
    synth.load(sfz)
    return synth


class MirroredClock:
    """Copy of the app's clock inside the piano process: the last ClockState and duration received."""

    def __init__(self) -> None:
        self.duration = 0.0
        self._state = ClockState()

    def state(self) -> ClockState:
        return self._state

    def adopt(self, state: ClockState, duration: float) -> None:
        self.duration = duration
        self._state = state


class PianoHost:
    """Applies the app's orders to the engine and the output; returns the reply of those that have one."""

    def __init__(self, synth, output_factory: Callable[..., SoundDeviceOutput]) -> None:
        self.synth = synth
        self.clock = MirroredClock()
        self.engine = LivePianoEngine(synth, self.clock)
        self._output_factory = output_factory
        self.output_settings = OutputSettings()
        self._events = None
        self.output: SoundDeviceOutput | None = None

    def handle(self, command: tuple) -> tuple | None:
        name, *arguments = command
        if name == "clock":
            self.clock.adopt(*arguments)
        elif name == "events":
            self._events = arguments[0]
            self.engine.post_events(self._events)
        elif name == "transpose":
            self.engine.post_transpose(*arguments)
        elif name == "tuning":
            self.engine.post_tuning(tuning_frequency(*arguments))
        elif name == "loop":
            self.engine.post_loop(*arguments)
        elif name == "gain":
            self.engine.post_gain(*arguments)
        elif name == "output":
            return self._set_output(*arguments)
        elif name == "open":
            return self._open_output()
        elif name == "close":
            return self._close_output()
        else:
            raise ValueError(f"Unknown command for the live piano: {name}")
        return None

    def _open_output(self) -> tuple:
        if self.output is not None:
            return ("opened", self.output.latency, self.output.scheduling)
        # What was left sounding when the output closed does not continue on return: it starts from zero at the
        # current position.
        self.engine.post_events(self._events)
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
        self.synth.close()


def serve_piano(connection: Connection, parent_pid: int, synth_loader: Callable[[], object],
                output_factory: Callable[..., SoundDeviceOutput]) -> None:
    """Loads the piano, reports whether it is ready or why not, and handles orders until "shutdown", the Pipe closing
    or the app's death. It runs in the piano process (and in a thread in the tests)."""
    began = time.perf_counter()
    resident_before = read_peak_resident_mb()
    try:
        synth = synth_loader()
    except CodedError as error:
        connection.send(("failed", error.info))
        return
    except Exception as error:
        # Any other failure of the loader (a broken library, an unexpected sfizz error) still gets an answer: without
        # it the app would only see the process end.
        logger.exception("The live piano could not start")
        connection.send(("failed", ErrorInfo("live-piano-start-failed", detail=str(error) or type(error).__name__)))
        return
    resident_after = read_peak_resident_mb()
    connection.send(("ready", time.perf_counter() - began, (resident_after - resident_before) * float(1 << 20)))
    host = PianoHost(synth, output_factory)
    try:
        serve_connection(connection, parent_pid, host.handle, process_name="live piano")
    finally:
        host.close()


def run_piano_process(connection: Connection, parent_pid: int) -> None:
    """Entry point of the piano process (multiprocessing "spawn")."""
    limit_realtime_cpu()
    serve_piano(connection, parent_pid, load_sfizz_synth, SoundDeviceOutput)
