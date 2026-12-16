"""Track mixer process: reading the tracks, the mix, the single stretcher and the audio output run in their own
process, with their own GIL (like the live piano: in the interface process the audio callback waited for the GIL
behind Qt's repainting and emptied the buffer). Without Qt.

The app sends orders through a multiprocessing Pipe (tuples: load a work's tracks, change the set of tracks without
cutting (a curated unit recovered or removed), gains, speed and pitch, loop, volume, jump, hold, play, switch to the
Optimize proxy, the click's grid and settings, the count-in, the output's driver, device and buffer, open and close the
output) and receives replies: loaded, failed, output opened or closed, output changed or not (with the previous settings
back), count-in finished, the new underflows when there are and, about 30 times per second while it sounds, the position
that is heard (in work seconds, with its monotonic instant, which is the same in both processes), the level of each
track and of the output, per channel (left, right), and how many jumps it had received by then. If the app dies, the
process notices through the closed Pipe or through os.getppid()."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path

import numpy as np

from zapada.audio.audio_output import limit_realtime_cpu, open_output_stream
from zapada.audio.click import ClickGrid
from zapada.audio.equalizer import EqChain
from zapada.audio.host_loop import PARENT_WATCH_SECONDS, serve_connection
from zapada.audio.memory_lock import lock_process_memory
from zapada.audio.mix_output import MixOutput
from zapada.audio.mix_pipeline import MixPipeline, ProxyPipeline
from zapada.audio.output_devices import DEFAULT_SAMPLE_RATE, OUTPUT_CHANNELS, OutputSettings, valid_buffer
from zapada.audio.track_mix import open_sources, track_levels
from zapada.errors import CodedError, ErrorInfo
from zapada.separation.stems import present_children

logger = logging.getLogger(__name__)

REPORT_INTERVAL_SECONDS = 1.0 / 30.0


@dataclass(frozen=True, slots=True)
class MixAudio:
    """Speed and pitch of the mix: `is_coupled` moves the pitch with the speed, like a tape."""

    speed: float = 1.0
    pitch_semitones: float = 0.0
    is_coupled: bool = False


@dataclass(frozen=True, slots=True)
class ClickSettings:
    is_enabled: bool = False
    amplitude: float = 0.0


class MixHost:
    """Applies the app's orders to the pipeline and the output; returns the reply of those that have one."""

    def __init__(self, stream_factory: Callable | None = None) -> None:
        self._stream_factory = stream_factory or open_output_stream
        self.output: MixOutput | None = None
        self._stem_paths: dict[str, str] = {}
        self._children_of: dict[str, list[str]] = {}
        self._sample_rate = 0
        self._total_frames = 0
        self._gains: dict[str, float] = {}
        self._meter_gains: dict[str, float] = {}
        self._pans: dict[str, float] = {}
        self._eqs: dict[str, EqChain] = {}
        self._audio = MixAudio()
        self._loop: tuple[float | None, float | None] = (None, None)
        self._proxy: tuple[str, float] | None = None
        self._click_grid: ClickGrid | None = None
        self._click = ClickSettings()
        self._last_report = 0.0
        self._output_settings = OutputSettings()
        self._reported_underflows = 0
        # Every jump order received, applied or not (with nothing loaded it is dropped): the app counts the ones it
        # sent and discards the positions reported before its last jump arrived.
        self.seeks_received = 0

    def handle(self, command: tuple) -> tuple | None:
        name, *arguments = command
        if name == "seek":
            self.seeks_received += 1
        handlers = {
            "load": self._load, "unload": self._unload, "sources": self._set_sources, "gains": self._set_gains,
            "audio": self._set_audio,
            "loop": self._set_loop, "master": self._set_master, "seek": self._seek, "hold": self._hold,
            "play": self._play, "proxy": self._set_proxy,
            "click_grid": self._set_click_grid, "click": self._set_click, "count_in": self._count_in,
            "open": self._open_output, "close": self._close_output, "output": self._set_output,
        }
        if name not in handlers:
            raise ValueError(f"Unknown command for the mixer: {name}")
        if self.output is None and name not in ("load", "unload", "output"):
            logger.debug("No mix is loaded: the %s order is dropped", name)
            return None
        return handlers[name](*arguments)

    def _frame(self, seconds: float | None) -> int | None:
        return None if seconds is None else round(seconds * self._sample_rate)

    def _build_live(self) -> MixPipeline:
        audio = self._audio
        sources = open_sources(self._stem_paths, self._sample_rate)
        total = max((source.frames for source in sources.values()), default=0)
        pipeline = MixPipeline(sources, self._sample_rate, total, audio.speed, audio.pitch_semitones,
                               audio.is_coupled, self._gains, self._meter_gains, self._pans, self._eqs)
        pipeline.set_loop(*(self._frame(seconds) for seconds in self._loop))
        return pipeline

    def _load(self, stem_paths: dict[str, str], sample_rate: int, gains: dict[str, float],
              audio: tuple[float, int, bool], meter_gains: dict[str, float] | None = None,
              pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> tuple:
        self._unload()
        self._stem_paths, self._sample_rate = dict(stem_paths), sample_rate
        self._pans, self._eqs = dict(pans or {}), dict(eqs or {})
        self._children_of = present_children(stem_paths)
        self._gains, self._meter_gains, self._audio = dict(gains), dict(meter_gains or {}), MixAudio(*audio)
        self._loop, self._proxy = (None, None), None
        try:
            pipeline = self._build_live()
        except CodedError as error:
            return ("failed", error.info)
        self._prepare(pipeline, 0)
        self._total_frames = pipeline.total_frames
        self.output = MixOutput(pipeline, self._output_settings, stream_factory=self._stream_factory)
        self._reported_underflows = 0
        self.output.click.set_grid(self._click_grid)
        self._apply_click()
        return ("loaded", self._total_frames / sample_rate)

    def _unload(self) -> None:
        output, self.output = self.output, None
        if output is None:
            return
        output.stop()
        output.pipeline.close()
        self._close_retired(output)

    def _close_retired(self, output: MixOutput) -> None:
        for pipeline in output.collect_retired():
            pipeline.close()

    def _set_gains(self, gains: dict[str, float], meter_gains: dict[str, float] | None = None,
                   pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> None:
        self._gains, self._meter_gains, self._pans = dict(gains), dict(meter_gains or {}), dict(pans or {})
        self._eqs = dict(eqs or {})
        if self._proxy is None:
            self.output.call(lambda pipeline: pipeline.set_gains(self._gains, self._meter_gains, self._pans,
                                                                 self._eqs))

    def _set_sources(self, stem_paths: dict[str, str], gains: dict[str, float], meter_gains: dict[str, float],
                     pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> tuple | None:
        """Another set of tracks of the same work (a curated unit was recovered or removed): the live mix is rebuilt
        with the new tracks from the position that is sounding, without closing the output."""
        self._stem_paths = dict(stem_paths)
        self._gains, self._meter_gains, self._pans = dict(gains), dict(meter_gains), dict(pans or {})
        self._eqs = dict(eqs or {})
        if self._proxy is not None:
            return None
        position = round(self.output.media_frame())
        try:
            pipeline = self._build_live()
        except CodedError as error:
            return ("failed", error.info)
        self._prepare(pipeline, position)
        pipeline.seek(position)
        self.output.set_pipeline(pipeline)
        return None

    def _set_audio(self, speed: float, pitch_semitones: float, is_coupled: bool) -> None:
        self._audio = MixAudio(speed, pitch_semitones, is_coupled)
        if self._proxy is None:
            self.output.call(lambda pipeline: pipeline.set_audio(speed, pitch_semitones, is_coupled))

    def _loop_start_frame(self) -> int | None:
        start, end = self._loop
        return None if start is None or end is None else self._frame(start)

    def _prepare(self, pipeline: MixPipeline | ProxyPipeline, position: int) -> None:
        """A pipeline that is going to sound: its tracks are read ahead, with A of the loop and the position where it
        starts already decoded."""
        pipeline.start_read_ahead()
        pipeline.prefetch_loop(self._loop_start_frame())
        pipeline.prefetch_jump(position)

    def _set_loop(self, start: float | None, end: float | None) -> None:
        self._loop = (start, end)
        self.output.pipeline.prefetch_loop(self._loop_start_frame())
        self.output.click.set_loop(start, end)
        self.output.call(lambda pipeline: pipeline.set_loop(self._frame(start), self._frame(end)))

    def _set_master(self, amplitude: float) -> None:
        self.output.set_master_gain(amplitude)

    def _seek(self, seconds: float, is_holding: bool) -> None:
        frame = self._frame(seconds)
        self.output.pipeline.prefetch_jump(frame)
        self.output.seek(frame, is_holding)

    def _hold(self, is_holding: bool) -> None:
        self.output.set_holding(is_holding)

    def _play(self, is_playing: bool) -> None:
        self.output.set_playing(is_playing)

    def _set_click_grid(self, times: list[float] | None, accents: list[bool] | None = None) -> None:
        """The work's beat grid (seconds and first beat of each bar); None removes it."""
        self._click_grid = None if not times else ClickGrid(np.asarray(times, dtype=np.float64),
                                                            np.asarray(accents, dtype=bool))
        self.output.click.set_grid(self._click_grid)

    def _set_click(self, is_enabled: bool, amplitude: float) -> None:
        """The click settings outlive the output: loading another work keeps them, like the grid."""
        self._click = ClickSettings(is_enabled, max(0.0, float(amplitude)))
        self._apply_click()

    def _apply_click(self) -> None:
        self.output.click.is_enabled = self._click.is_enabled
        self.output.click.gain = self._click.amplitude

    def _count_in(self, bars: int) -> None:
        """Plays with `bars` bars of count-in; when it finishes, playback continues and it is reported."""
        self.output.begin_count_in(bars)

    def _set_proxy(self, path: str | None, proxy_speed: float) -> tuple | None:
        """Switches to the proxy (path) or back to the live mix (None), from the position that is sounding."""
        position = round(self.output.media_frame())
        try:
            if path is None:
                pipeline = self._build_live()
            else:
                pipeline = ProxyPipeline(Path(path), self._sample_rate, self._total_frames, proxy_speed)
                pipeline.set_loop(*(self._frame(seconds) for seconds in self._loop))
        except CodedError as error:
            return ("failed", error.info)
        self._prepare(pipeline, position)
        pipeline.seek(position)
        self._proxy = None if path is None else (path, proxy_speed)
        self.output.set_pipeline(pipeline)
        return None

    def _set_output(self, host_api: str, device: str, buffer_frames: int) -> tuple | list[tuple]:
        """Another driver, device or buffer (Settings > Audio). An open output is reopened with them without moving
        the playhead; a closed one is tried by opening and closing a stream. If it does not open, the previous
        settings stay and the reply carries them back; if not even the previous output opens again, the mix fails too
        (the app goes back to the original audio)."""
        settings = OutputSettings(str(host_api), str(device), valid_buffer(buffer_frames))
        previous = self._output_settings
        was_open = self.output is not None and self.output.is_open
        try:
            if was_open:
                self.output.reconfigure(settings)
            else:
                self._probe(settings)
        except CodedError as error:
            failure = ("output_failed", ErrorInfo("audio-output-failed", detail=error.info.detail),
                       (previous.host_api, previous.device, previous.buffer_frames))
            if was_open and not self.output.is_open:
                return [failure, ("failed", error.info)]
            return failure
        self._output_settings = settings
        if self.output is None or not self.output.is_open:
            if self.output is not None:
                self.output.settings = settings
            rate = self._sample_rate or DEFAULT_SAMPLE_RATE
            return ("output", settings.suggested_latency(rate), settings.block_frames, "")
        return ("output", self.output.latency, settings.block_frames, self.output.scheduling)

    def _probe(self, settings: OutputSettings) -> None:
        """Opens and closes a stream with the settings, without playing: CodedError if the device does not open."""
        def silence(outdata, _frames, _time_info, _status) -> None:
            outdata.fill(0.0)

        stream = self._stream_factory(
            settings=settings, samplerate=self._sample_rate or DEFAULT_SAMPLE_RATE, channels=OUTPUT_CHANNELS,
            blocksize=settings.block_frames, dtype="float32",
            latency=settings.suggested_latency(self._sample_rate or DEFAULT_SAMPLE_RATE), callback=silence)
        stream.close()

    def _open_output(self) -> tuple:
        if self.output.is_open:
            return ("opened", self.output.latency, self.output.scheduling)
        try:
            self.output.start()
        except CodedError as error:
            return ("failed", error.info)
        return ("opened", self.output.latency, self.output.scheduling)

    def _close_output(self) -> tuple:
        if not self.output.is_open:
            return ("closed", 0, 0, 0.0)
        self.output.stop()
        return ("closed", self.output.blocks, self.output.underflows, self.output.max_busy_seconds)

    def report(self, now: float) -> tuple | None:
        """Position that is heard and level of each track, at most every REPORT_INTERVAL_SECONDS while it sounds."""
        if self.output is None:
            return None
        self._close_retired(self.output)
        if self.output.take_count_in_done():
            return ("counted_in",)
        if self.output.underflows > self._reported_underflows:
            new_underflows = self.output.underflows - self._reported_underflows
            self._reported_underflows = self.output.underflows
            return ("underflows", new_underflows)
        if not self.output.is_open or not self.output.is_sounding():
            return None
        if now - self._last_report < REPORT_INTERVAL_SECONDS:
            return None
        self._last_report = now
        seconds = self.output.media_frame(now) / self._sample_rate
        levels = {name: (0.0, 0.0) for name in self._stem_paths} | track_levels(self.output.take_peaks(),
                                                                                self._children_of)
        return ("position", seconds, now, levels, self.output.take_master_peaks(), self.seeks_received)

    def poll_seconds(self) -> float:
        """How long the service loop waits for an order: short while the output is open, so the position is reported
        on time; with no output open there is nothing to report and it only wakes up to watch the app."""
        if self.output is None or not self.output.is_open:
            return PARENT_WATCH_SECONDS
        return REPORT_INTERVAL_SECONDS / 2

    def close(self) -> None:
        self._unload()


def serve_mix(connection: Connection, parent_pid: int, host: MixHost) -> None:
    """Handles orders until "shutdown", the Pipe closing or the app's death, and reports the position while it sounds.
    It runs in the mixer process (and in a thread in the tests)."""
    try:
        serve_connection(connection, parent_pid, host.handle, process_name="mixer",
                         poll_seconds=host.poll_seconds, report=host.report)
    finally:
        host.close()


def run_mix_process(connection: Connection, parent_pid: int) -> None:
    """Entry point of the mixer process (multiprocessing "spawn")."""
    limit_realtime_cpu()
    lock_process_memory()
    serve_mix(connection, parent_pid, MixHost())
