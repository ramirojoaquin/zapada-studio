"""The live voices inside the app: it starts the voices process (zapada.audio.live_voices_host) the first time a track
asks to sound live, and passes it each voice (its sound, its events and its gain and pan), the voices to load first,
the clock, the loop and when to open or close the audio output. A voice that fails (or a process that dies) is
reported, so the track is rendered instead."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QObject, Signal

from zapada.app.player.host_process import HostLink, HostProcess, start_host_process
from zapada.audio.instrument_sounds import ResolvedSound
from zapada.audio.live_voices import VoiceNotes, VoiceSpec, build_voice_events
from zapada.audio.live_voices_host import run_voices_process
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import ClockState, PlaybackClock
from zapada.audio.sfizz_library import find_libsfizz
from zapada.errors import ErrorInfo

logger = logging.getLogger(__name__)


def start_voices_process() -> HostLink:
    return start_host_process(run_voices_process, "live-voices")


def is_libsfizz_available() -> bool:
    return find_libsfizz() is not None


@dataclass(frozen=True)
class LiveTrack:
    """A track that plays live: its sound, its notes and its audio (the level the voice is matched to)."""

    sound: ResolvedSound
    notes: VoiceNotes
    reference_audio: str = ""


class VoiceState(Enum):
    LOADING = "loading"
    READY = "ready"


class LiveVoices(QObject):
    """State of the live voices for the interface. Tests replace `host_starter` (a thread with fake synthesizers and
    output) and `is_supported`."""

    voice_ready = Signal(str)
    voice_failed = Signal(str, object)
    _replied = Signal(object)

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None,
                 host_starter: Callable[[], HostLink] = start_voices_process,
                 is_supported: Callable[[], bool] = is_libsfizz_available) -> None:
        super().__init__(parent)
        self.clock = clock
        self._is_supported = is_supported
        self._host = HostProcess("live-voices", host_starter, self._replied.emit)
        self._tracks: dict[str, LiveTrack] = {}
        self._states: dict[str, VoiceState] = {}
        self._levels: dict[str, tuple[float, float]] = {}
        self._wanted: frozenset[str] = frozenset()
        self._transpose = 0
        self._fine_semitones = 0.0
        self._loop: tuple[float, float] | None = None
        self._is_active = False
        self._is_output_open = False
        self._is_failed = False
        self._is_closed = False
        self._is_enabled = False
        self.output_settings = OutputSettings()
        self._replied.connect(self._on_reply)

    def enable(self) -> None:
        """The app turns the live voices on once its window is up (as the live piano starts loading); until then every
        track is rendered."""
        self._is_enabled = True

    def is_available(self) -> bool:
        """Whether a track can be asked to sound live: the app enabled them, libsfizz is there and the process has not
        failed."""
        return self._is_enabled and self._is_supported() and not self._is_failed and not self._is_closed

    def live_tracks(self) -> tuple[str, ...]:
        """The tracks asked to sound live (loading or ready)."""
        return tuple(self._tracks)

    def is_voice_ready(self, track: str) -> bool:
        return self._states.get(track) == VoiceState.READY

    def is_voice_loading(self, track: str) -> bool:
        return self._states.get(track) == VoiceState.LOADING

    def loading_tracks(self) -> frozenset[str]:
        return frozenset(track for track, state in self._states.items() if state == VoiceState.LOADING)

    def set_tracks(self, tracks: dict[str, LiveTrack]) -> bool:
        """The tracks that sound live from now on: the new ones (or with another sound) start loading, the ones that are
        gone are removed. Nothing is started if there are none. Returns whether anything changed."""
        is_changed = False
        for track in [name for name, current in self._tracks.items()
                      if name not in tracks or tracks[name].sound != current.sound]:
            self._remove(track)
            is_changed = True
        if tracks:
            self._start_host()
        for track, live in tracks.items():
            if track in self._tracks:
                if not live.notes.is_same(self._tracks[track].notes):
                    self._tracks[track] = live
                    self._send(("events", track, self._events(live)))
                    is_changed = True
                continue
            is_changed = True
            self._tracks[track] = live
            self._states[track] = VoiceState.LOADING
            self._send(("voice", track, VoiceSpec(live.sound, live.reference_audio),
                        build_voice_events(live.notes, live.sound.sound, 0)))
            self._send(("events", track, self._events(live)))
            self._send_levels(track)
        return is_changed

    def _remove(self, track: str) -> None:
        self._tracks.pop(track, None)
        self._states.pop(track, None)
        self._levels.pop(track, None)
        self._send(("remove", track))

    def _events(self, live: LiveTrack):
        return build_voice_events(live.notes, live.sound.sound, self._transpose)

    def _start_host(self) -> None:
        if self._host.is_running or self._is_failed or self._is_closed:
            return
        self._host.start()
        self.clock.observers.append(self._send_clock)
        self._send_clock(self.clock.state(), self.clock.duration)
        self._send(self.output_settings.as_order())
        self._send(("loop", self._loop))
        self._send(("tuning", self._fine_semitones))
        self._send(("wanted", tuple(sorted(self._wanted))))
        if self._is_active:
            self._is_output_open = True
            self._send(("open",))

    def _send(self, command: tuple) -> None:
        if self._host.is_running:
            self._host.send(command)

    def _send_clock(self, state: ClockState, duration: float) -> None:
        self._send(("clock", state, duration))

    def set_levels(self, levels: dict[str, tuple[float, float]]) -> None:
        """Gain (mute, solo, volume and the master's included) and pan from -1 to 1 of each live track."""
        for track, level in levels.items():
            if track in self._tracks and self._levels.get(track) != level:
                self._levels[track] = level
                self._send_levels(track)

    def set_wanted(self, tracks) -> None:
        """The tracks that should sound as MIDI now: their voices load before the preloaded ones."""
        wanted = frozenset(tracks)
        if wanted != self._wanted:
            self._wanted = wanted
            self._send(("wanted", tuple(sorted(wanted))))

    def _send_levels(self, track: str) -> None:
        if track in self._levels:
            self._send(("levels", track, *self._levels[track]))

    def set_transpose(self, semitones: int) -> None:
        """Whole semitones: the events are fitted to each SFZ again."""
        if semitones == self._transpose:
            return
        self._transpose = semitones
        for track, live in self._tracks.items():
            self._send(("events", track, self._events(live)))

    def set_fine_tuning(self, semitones: float) -> None:
        """The fine tuning (cents and reference A, in semitones): the voices play that much higher, as the recorded
        audio does."""
        if semitones == self._fine_semitones:
            return
        self._fine_semitones = semitones
        self._send(("tuning", semitones))

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self._loop = loop
        self._send(("loop", loop))

    def set_output(self, settings: OutputSettings) -> None:
        """The driver, device and buffer of Settings > Audio: an open output reopens on them."""
        if settings == self.output_settings:
            return
        self.output_settings = settings
        self._send(settings.as_order())

    def set_active(self, is_active: bool) -> None:
        """Opens the audio output while some live voice has to sound and closes it when not."""
        if is_active == self._is_active:
            return
        self._is_active = is_active
        if not is_active:
            self._close_output()
        elif self._host.is_running:
            self._is_output_open = True
            self._send(("open",))

    def _close_output(self) -> None:
        if self._is_output_open:
            self._is_output_open = False
            self._send(("close",))

    def _on_reply(self, reply: tuple) -> None:
        name, *arguments = reply
        if name == "voice_ready":
            self._on_voice_ready(*arguments)
        elif name == "voice_failed":
            self._on_voice_failed(*arguments)
        elif name == "failed":
            self._is_output_open = False
            self._fail_all(arguments[0])
        elif name == "opened":
            latency, scheduling = arguments
            logger.info("Live voices output open: latency %.1f ms, %s", latency * 1000, scheduling)
        elif name == "closed":
            logger.info("Live voices output closed: %d blocks, %d buffer underflows", *arguments)
        elif name == "ended" and not self._is_closed:
            self._fail_all(ErrorInfo("live-piano-process-ended"))

    def _on_voice_ready(self, track: str, seconds: float, resident_bytes: float) -> None:
        if self._states.get(track) != VoiceState.LOADING:
            return
        logger.info("Live voice of %s ready in %.1f s (memory +%.0f MB)", track, seconds, resident_bytes / 1e6)
        self._states[track] = VoiceState.READY
        self.voice_ready.emit(track)

    def _on_voice_failed(self, track: str, info: ErrorInfo) -> None:
        if track not in self._tracks:
            return
        logger.warning("Live voice of %s not available, it is rendered instead: %s", track, info)
        self._tracks.pop(track)
        self._states.pop(track, None)
        self._levels.pop(track, None)
        self.voice_failed.emit(track, info)

    def _fail_all(self, info: ErrorInfo) -> None:
        logger.error("Live voices not available: %s", info)
        self._is_failed = True
        for track in list(self._tracks):
            self._on_voice_failed(track, info)

    def shutdown(self) -> None:
        if self._send_clock in self.clock.observers:
            self.clock.observers.remove(self._send_clock)
        self._close_output()
        self._is_closed = True
        self._host.shutdown()
