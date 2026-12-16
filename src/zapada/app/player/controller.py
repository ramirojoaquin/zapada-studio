"""Player controller over mpv: transport, speed and pitch, loops and practice, listening modes and volume. The track mix
is in mix_control.py, Optimize in proxy_optimization.py and the video widget in mpv_video.py."""
from __future__ import annotations

import logging
import time
import weakref
from collections.abc import Callable
from pathlib import Path

import mpv
from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, Signal

from zapada.app.player.click_control import ClickControlMixin
from zapada.app.player.listening import (
    DEFAULT_LISTENING_MODE,
    ListeningMode,
    listening_gains,
    live_piano_amplitude,
    mix_amplitude,
    mpv_volume,
)
from zapada.app.player.live_piano import LivePiano
from zapada.app.player.live_voices import LiveVoices
from zapada.app.player.mix_control import MixControlMixin
from zapada.app.player.pitch_speed import (
    DEFAULT_FINE_CENTS,
    DEFAULT_REFERENCE_HZ,
    AudioSettings,
    apply_audio_settings,
    clamp_fine_cents,
    clamp_reference_hz,
    coupled_speed_percent,
    fine_tuning_semitones,
    plan_audio,
)
from zapada.app.player.practice import LoopBounds, PracticeSession, has_loop_wrapped
from zapada.app.player.proxy_optimization import ProxyOptimizationMixin
from zapada.app.player.track_mixer import TrackMixer
from zapada.app.ui.workers import post_to_main_thread
from zapada.audio.audio_output import is_null_output
from zapada.audio.mix_state import TrackSource
from zapada.audio.output_devices import MpvAudioOutput, OutputSettings, mpv_audio_output
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.playback_limits import (
    DEFAULT_SPEED_PERCENT,
    DEFAULT_VOLUME_PERCENT,
    MAX_SPEED_PERCENT,
    MIN_SPEED_PERCENT,
    SPEED_STEP_PERCENT,
)

logger = logging.getLogger(__name__)

DEFAULT_TRANSPOSE_SEMITONES = 0
MAX_TRANSPOSE_SEMITONES = 12
SILENT_SAMPLE_RATE = 8000
# mpv properties the controller observes, with the name of the method that receives them in the UI thread. They go
# by name and not as stored methods: a method stored in the controller would refer to the controller itself (a
# reference cycle).
MPV_PROPERTY_OBSERVERS = (
    ("time-pos", "_on_time_observed"),
    ("pause", "_on_pause_observed"),
    ("duration", "_on_duration_observed"),
    ("ab-loop-a", "_on_loop_observed"),
    ("ab-loop-b", "_on_loop_observed"),
)


def clamp_speed_percent(percent: int) -> int:
    return max(MIN_SPEED_PERCENT, min(MAX_SPEED_PERCENT, percent))


def silent_source_url(duration: float) -> str:
    """mpv silence source for a work without audio: mpv still drives the clock (speed, seeks, loops)."""
    return f"av://lavfi:anullsrc=r={SILENT_SAMPLE_RATE}:cl=mono:d={duration:.3f}"


class PlayerController(ClickControlMixin, MixControlMixin, ProxyOptimizationMixin, QObject):
    """Wraps an mpv instance: transport, speed, transposition, A-B loop and practice."""

    position_changed = Signal(float)
    pause_changed = Signal(bool)
    speed_changed = Signal(int)
    transpose_changed = Signal(int)
    tuning_changed = Signal(int, int)
    coupling_changed = Signal(bool)
    duration_changed = Signal(float)
    loop_changed = Signal(object, object)
    file_loaded = Signal()
    practice_changed = Signal()
    click_changed = Signal()
    error_occurred = Signal(str)
    listening_changed = Signal()
    midi_loading_changed = Signal()  # the tracks whose MIDI sound is being prepared, or how far along they are
    # Track mixer (API for the interface, docs/app.md): the new state after each change, the level of each track from 0
    # to 1 about 30 times a second while the mix sounds, and the Optimize proxy ready, invalidated or stopped without a
    # proxy (the job failed or was cancelled).
    mix_state_changed = Signal(object)
    track_levels_changed = Signal(dict)
    # The level per channel of each track, {track: (left, right)}, and that of the main output (left, right).
    track_stereo_levels_changed = Signal(dict)
    master_levels_changed = Signal(tuple)
    levels_cleared = Signal()
    # The Other curation of the open work changed (a unit was recovered, removed, answered or confirmed): the panel
    # tracks are rebuilt with `curated_tracks()`.
    curation_changed = Signal()
    # The user made a new change in the mixer (a new step to undo).
    mix_edited = Signal()
    optimize_ready = Signal()
    optimize_invalidated = Signal()
    optimize_stopped = Signal()
    live_renders_requested = Signal(object)  # tracks that play live and Optimize needs rendered


    def __init__(self, player: mpv.MPV, parent: QObject | None = None, track_mixer: TrackMixer | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.clock = PlaybackClock()
        self.speed_percent = DEFAULT_SPEED_PERCENT
        # The user's own speed: it applies in independent mode and comes back when uncoupling.
        self.independent_speed_percent = DEFAULT_SPEED_PERCENT
        self.is_coupled = False
        self.transpose_semitones = DEFAULT_TRANSPOSE_SEMITONES
        self.fine_cents = DEFAULT_FINE_CENTS
        self.reference_hz = DEFAULT_REFERENCE_HZ
        self.loop_start: float | None = None
        self.loop_end: float | None = None
        self.practice: PracticeSession | None = None
        self.listening_mode = DEFAULT_LISTENING_MODE
        self.transcription_path: Path | None = None
        self.volume_percent = DEFAULT_VOLUME_PERCENT
        self.is_muted = False
        self.live_piano: LivePiano | None = None
        self.live_voices: LiveVoices | None = None
        self.has_recording = True
        self._fixed_duration: float | None = None
        self._previous_time = 0.0
        # From a seek until mpv restarts playback at its target, time-pos still reports where mpv was (or an earlier
        # seek's target): the clock already jumped and ignores it. A seek counts as pending until mpv replies to it.
        self._is_seeking = False
        self._pending_seek_replies = 0
        self.is_terminated = False
        self.track_mixer = track_mixer or TrackMixer(self)
        # Where mpv sounds (the original audio, before separating): it follows Settings > Audio like the mixer.
        self._mpv_audio = MpvAudioOutput()
        # The last mpv position and when it arrived: the mix keeps the video in sync with it.
        self._mpv_time: tuple[float, float] | None = None
        self._init_mix()
        self._init_click()
        self._init_optimization()
        self.track_mixer.loaded.connect(self._on_mix_loaded)
        self.track_mixer.failed.connect(self._on_mix_failed)
        self.track_mixer.ended.connect(self._on_mix_process_ended)
        self.track_mixer.counted_in.connect(self._on_counted_in)
        self.track_mixer.position_reported.connect(self._on_mix_position)
        self.track_mixer.output_changed.connect(self._on_output_changed)
        self._mpv_property_callbacks = [(name, self._bridge_to_main_thread(method_name))
                                        for name, method_name in MPV_PROPERTY_OBSERVERS]
        self._mpv_event_callback = self._bridge_event_to_main_thread()
        for name, callback in self._mpv_property_callbacks:
            player.observe_property(name, callback)
        player.register_event_callback(self._mpv_event_callback)

    def _bridge_to_main_thread(self, method_name: str):
        """Function mpv calls from its event thread: it passes the call to the UI thread without holding the controller
        (releasing the last reference to a Qt object in the mpv thread breaks the Shiboken registry)."""
        method_ref = weakref.WeakMethod(getattr(self, method_name))

        def callback(*arguments: object) -> None:
            post_to_main_thread(method_ref, *arguments)

        return callback

    def _bridge_event_to_main_thread(self):
        """Like `_bridge_to_main_thread`, but it passes only the id of the event: the event python-mpv gives is mpv's
        own memory, valid until mpv waits for the next event (and freed when mpv ends), so it is read here, in the mpv
        thread. Read later in the UI thread it was already another event (the playback restarts never arrived) or freed
        memory."""
        event_ref = weakref.WeakMethod(self._on_mpv_event)

        def callback(event: mpv.MpvEvent) -> None:
            post_to_main_thread(event_ref, event.event_id.value)

        return callback

    def _on_mpv_event(self, event_id: int) -> None:
        if event_id == mpv.MpvEventID.FILE_LOADED:
            self.file_loaded.emit()
        elif event_id == mpv.MpvEventID.PLAYBACK_RESTART:
            if self._pending_seek_replies == 0:
                self._is_seeking = False
            self._release_mix_hold()

    def _forget_mpv_observers(self) -> None:
        """mpv holds the methods that observe it and the controller holds mpv: releasing them on close breaks that
        cycle, and the controller is freed at once, in the main thread (not whenever the garbage collector runs)."""
        for name, callback in self._mpv_property_callbacks:
            self.player.unobserve_property(name, callback)
        self.player.unregister_event_callback(self._mpv_event_callback)

    def _on_time_observed(self, _name: str, value: float | None) -> None:
        if value is None or self._is_seeking:
            return
        position = float(value)
        self._mpv_time = (position, time.monotonic())
        # With the mix sounding the clock follows the audio engine (_on_mix_position); paused, it follows mpv (frame by
        # frame, seeks).
        if not self.is_mix_sounding or not self.clock.is_playing:
            self.clock.observe(position)
        self._count_loop_repetition(position)
        self._previous_time = position
        self.position_changed.emit(position)

    def _on_pause_observed(self, _name: str, value: bool | None) -> None:
        if value is None:
            return
        is_paused = bool(value)
        self.clock.set_playing(not is_paused)
        if self.is_mix_sounding:
            if is_paused:
                self.track_mixer.send("play", False)
                self._clear_levels()
            elif self._is_mix_started_by_count_in:
                self._is_mix_started_by_count_in = False
            else:
                # The mix starts where the clock stayed during the pause (mpv moved it, frame steps included).
                self.track_mixer.send("seek", self.clock.now(), False)
                self.track_mixer.send("play", True)
        self.pause_changed.emit(is_paused)

    def _on_duration_observed(self, _name: str, value: float | None) -> None:
        if value is None or self._fixed_duration is not None:
            return
        duration = float(value)
        self.clock.duration = duration
        self.duration_changed.emit(duration)

    def _on_loop_observed(self, _name: str, _value: float | str | None) -> None:
        self.loop_start = self._read_loop_point("ab-loop-a")
        self.loop_end = self._read_loop_point("ab-loop-b")
        if self.practice is not None and not self.has_loop():
            self.stop_practice()
        if self.live_piano is not None:
            self.live_piano.set_loop((self.loop_start, self.loop_end) if self.has_loop() else None)
        if self.live_voices is not None:
            self.live_voices.set_loop((self.loop_start, self.loop_end) if self.has_loop() else None)
        if self._is_mix_loaded:
            self.track_mixer.send("loop", *self._mix_loop())
        self.loop_changed.emit(self.loop_start, self.loop_end)

    def _mix_loop(self) -> tuple[float | None, float | None]:
        return (self.loop_start, self.loop_end) if self.has_loop() else (None, None)

    def _read_loop_point(self, name: str) -> float | None:
        try:
            value = getattr(self.player, name.replace("-", "_"))
        except (mpv.ShutdownError, SystemError):
            return None
        return float(value) if isinstance(value, (int, float)) else None

    def _run(self, failure_message: str, action) -> bool:
        """Runs an mpv command; a failure is reported to the interface and logged with `failure_message` (an
        untranslated "Could not ...: {error}"). False if it did not run."""
        if self.is_terminated:
            return False
        try:
            action()
        except (mpv.ShutdownError, SystemError, TypeError, ValueError) as error:
            self._report_failure(failure_message, str(error))
            return False
        return True

    def _run_async(self, failure_message: str, *command: str, on_reply: Callable[[bool], None] | None = None) -> None:
        """mpv command without waiting for its answer: a seek while mpv loads or decodes can take up to 100 ms to
        return and would freeze the interface. The failure arrives from the mpv event thread through a signal;
        `on_reply` gets, in the main thread, whether mpv ran the command (False at once if it could not be sent)."""
        report_ref = weakref.WeakMethod(self._report_failure)
        reply_ref = weakref.WeakMethod(on_reply) if on_reply is not None else None

        def on_mpv_reply(error: Exception | None, _result: object) -> None:
            if error is not None:
                post_to_main_thread(report_ref, failure_message, str(error))
            if reply_ref is not None:
                post_to_main_thread(reply_ref, error is None)

        is_sent = self._run(failure_message, lambda: self.player.command_async(*command, callback=on_mpv_reply))
        if not is_sent and on_reply is not None:
            on_reply(False)

    def _report_failure(self, message: str, error: str) -> None:
        """`message` is the whole sentence of the failed action, untranslated ("Could not seek: {error}"): each
        language translates it whole, never an action dropped into a shared sentence."""
        logger.error("mpv: %s", message.format(error=error))
        self.error_occurred.emit(QCoreApplication.translate("Player", message).format(error=error))

    def load(self, video: Path) -> None:
        self._fixed_duration = None
        self._run(QT_TRANSLATE_NOOP("Player", "Could not load the video: {error}"),
                  lambda: self.player.loadfile(str(video)))

    def load_silence(self, duration: float) -> None:
        """A work without audio with the live piano: mpv plays silence of that length to drive the clock. The length mpv
        reports for that source is an estimate, so the work's length is used."""
        self._fixed_duration = duration
        self.clock.duration = duration
        self._run(QT_TRANSLATE_NOOP("Player", "Could not load the video: {error}"),
                  lambda: self.player.loadfile(silent_source_url(duration)))
        self.duration_changed.emit(duration)

    def attach_live_piano(self, live_piano: LivePiano) -> None:
        """The live piano replaces the rendered WAV as soon as it is ready; if it fails, the WAV stays."""
        self.live_piano = live_piano
        live_piano.set_output(self.track_mixer.output_settings)
        live_piano.ready.connect(self.apply_listening_mode)
        live_piano.failed.connect(lambda _info: self.apply_listening_mode())
        live_piano.set_transpose(self.transpose_semitones)
        live_piano.set_fine_tuning(self._fine_semitones())

    def attach_live_voices(self, live_voices: LiveVoices) -> None:
        """The tracks that play their MIDI live (zapada.audio.live_voices): each one replaces its recording as soon as
        its voice is ready; one that fails is reported so the work renders it instead."""
        self.live_voices = live_voices
        live_voices.set_output(self.track_mixer.output_settings)
        live_voices.voice_ready.connect(self._on_live_voice_ready)
        live_voices.voice_failed.connect(self._on_live_voice_failed)
        live_voices.set_transpose(self.transpose_semitones)
        live_voices.set_fine_tuning(self._fine_semitones())

    def set_audio_output(self, settings: OutputSettings) -> None:
        """The saved driver, device and buffer (Settings > Audio), at start: all of the app's sound goes there."""
        self.track_mixer.set_output(settings)
        self._spread_audio_output()

    def _on_output_changed(self, _latency: float, _block_frames: int) -> None:
        self._spread_audio_output()

    def _spread_audio_output(self) -> None:
        """The mixer has the output (Settings > Audio tries a new one there first): the live piano, the live voices
        and mpv follow it, so every sound of the app plays on the same device."""
        settings = self.track_mixer.output_settings
        if self.live_piano is not None:
            self.live_piano.set_output(settings)
        if self.live_voices is not None:
            self.live_voices.set_output(settings)
        if not is_null_output():
            self._set_mpv_audio_output(settings)

    def _set_mpv_audio_output(self, settings: OutputSettings) -> None:
        """mpv changes its device where it is (it keeps the position); a new JACK client on the same "jack" device
        needs its output reloaded."""
        def apply() -> None:
            wanted = mpv_audio_output(settings, [] if settings == OutputSettings() else self.player.audio_device_list)
            if wanted == self._mpv_audio:
                return
            if wanted == MpvAudioOutput() and settings != OutputSettings():
                logger.warning("mpv lists no output like %s: the original audio plays on the system default", settings)
            previous, self._mpv_audio = self._mpv_audio, wanted
            self.player.jack_port = wanted.jack_port
            self.player.audio_device = wanted.device
            if wanted.device == previous.device:
                self.player.command("ao-reload")

        self._run(QT_TRANSLATE_NOOP("Player", "Could not change what you hear: {error}"), apply)

    def is_silent_source(self) -> bool:
        return self._fixed_duration is not None

    def is_live_piano_ready(self) -> bool:
        return self.live_piano is not None and self.live_piano.is_ready()

    def has_loop(self) -> bool:
        return self.loop_start is not None and self.loop_end is not None

    def is_paused(self) -> bool:
        return not self.clock.is_playing

    def current_time(self) -> float:
        return self.clock.now()

    def toggle_pause(self) -> None:
        if self._is_counting_in:
            self._cancel_count_in()
            return
        if self.is_paused() and self._begin_count_in():
            return
        self._run(QT_TRANSLATE_NOOP("Player", "Could not pause: {error}"),
                  lambda: setattr(self.player, "pause", self.clock.is_playing))

    def pause(self) -> None:
        self._cancel_count_in()
        self._run(QT_TRANSLATE_NOOP("Player", "Could not pause: {error}"), lambda: setattr(self.player, "pause", True))

    def resume(self) -> None:
        self._run(QT_TRANSLATE_NOOP("Player", "Could not play: {error}"), lambda: setattr(self.player, "pause", False))

    def seek(self, seconds: float) -> None:
        """Absolute and exact position (hr-seek); the clock jumps at once so the interface does not wait for mpv."""
        target = max(0.0, min(seconds, self.clock.duration or seconds))
        self.clock.jump(target)
        self._previous_time = target
        if self.is_mix_sounding:
            # While sounding, the mix waits muted at the target until mpv shows the new frame.
            self._is_waiting_for_restart = self.clock.is_playing
            self.track_mixer.send("seek", target, self._is_waiting_for_restart)
            if self._is_waiting_for_restart:
                self._hold_timer.start()
        self._is_seeking = True
        self._pending_seek_replies += 1
        self._run_async(QT_TRANSLATE_NOOP("Player", "Could not seek: {error}"), "seek", str(target), "absolute+exact",
                        on_reply=self._on_seek_replied)
        self.position_changed.emit(target)

    def _on_seek_replied(self, is_done: bool) -> None:
        """A seek that failed brings no playback restart: with no other seek pending, mpv's time-pos counts again."""
        self._pending_seek_replies -= 1
        if not is_done and self._pending_seek_replies == 0:
            self._is_seeking = False

    def seek_relative(self, delta_seconds: float) -> None:
        self.seek(self.clock.now() + delta_seconds)

    def step_frame(self, direction: int) -> None:
        command = "frame-step" if direction > 0 else "frame-back-step"
        self._run_async(QT_TRANSLATE_NOOP("Player", "Could not step a frame: {error}"), command)

    def set_speed_percent(self, percent: int) -> None:
        """Own speed (independent mode). When coupled, the speed follows the transposition: the value is remembered for
        when it is uncoupled, but not applied."""
        self.independent_speed_percent = clamp_speed_percent(percent)
        if self.is_coupled:
            return
        self._apply_audio()

    def change_speed(self, steps: int) -> None:
        self.set_speed_percent(self.independent_speed_percent + steps * SPEED_STEP_PERCENT)

    def set_transpose(self, semitones: int) -> None:
        self.transpose_semitones = max(-MAX_TRANSPOSE_SEMITONES, min(MAX_TRANSPOSE_SEMITONES, semitones))
        self._apply_audio()
        if self.live_piano is not None:
            self.live_piano.set_transpose(self.transpose_semitones)
        if self.live_voices is not None:
            self.live_voices.set_transpose(self.transpose_semitones)
        self.transpose_changed.emit(self.transpose_semitones)

    @property
    def pitch_shift_semitones(self) -> float:
        """The pitch asked of the audio: the whole semitones plus the fine tuning (cents and reference A). The viewers
        use only `transpose_semitones`."""
        return self.transpose_semitones + fine_tuning_semitones(self.fine_cents, self.reference_hz)

    def _fine_semitones(self) -> float:
        return fine_tuning_semitones(self.fine_cents, self.reference_hz)

    def set_fine_tuning(self, cents: int, reference_hz: int) -> None:
        """Fine tuning: cents from -50 to +50 and reference A from 415 to 466 Hz. It only moves the audio."""
        self.fine_cents = clamp_fine_cents(cents)
        self.reference_hz = clamp_reference_hz(reference_hz)
        if self.live_piano is not None:
            self.live_piano.set_fine_tuning(self._fine_semitones())
        if self.live_voices is not None:
            self.live_voices.set_fine_tuning(self._fine_semitones())
        self._apply_audio()
        self.tuning_changed.emit(self.fine_cents, self.reference_hz)

    def set_coupled(self, is_coupled: bool) -> None:
        """Couples (or uncouples) pitch and tempo. The change does not move the position: only speed and pitch change.
        """
        if is_coupled == self.is_coupled:
            return
        if is_coupled:
            self.stop_practice()
        self.is_coupled = is_coupled
        self._apply_audio()
        self.coupling_changed.emit(is_coupled)

    def _apply_audio(self) -> None:
        """Speed and pitch of the current mode, in mpv, in the visual clock and in the interface."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.pitch_shift_semitones)
        self.speed_percent = (coupled_speed_percent(self.pitch_shift_semitones) if self.is_coupled
                              else self.independent_speed_percent)
        self.clock.set_speed(settings.speed)
        self._apply_mpv_audio()
        if self._is_mix_loaded:
            self.track_mixer.send("audio", *self._mixer_audio())
            self._invalidate_stale_proxy()
        self.speed_changed.emit(self.speed_percent)

    def _apply_mpv_audio(self) -> None:
        """mpv's own pitch and tempo. With the mix sounding mpv only follows the speed with its muted audio (it drives
        the video clock): the pitch and tempo heard are the mixer's."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.pitch_shift_semitones)
        if self.is_mix_sounding:
            settings = AudioSettings(speed=settings.speed, pitch_ratio=1.0, is_pitch_corrected=False)
        self._run(QT_TRANSLATE_NOOP("Player", "Could not change the speed: {error}"),
                  lambda: apply_audio_settings(self.player, settings))

    def set_loop(self, start: float | None, end: float | None) -> None:
        def apply() -> None:
            self.player.ab_loop_a = "no" if start is None else start
            self.player.ab_loop_b = "no" if end is None else end

        self._run(QT_TRANSLATE_NOOP("Player", "Could not set the loop: {error}"), apply)

    def cycle_loop_point(self) -> None:
        """L: the first time sets A, the second sets B and the third clears the loop."""
        position = self.clock.now()
        if self.loop_start is None:
            self.set_loop(position, None)
        elif self.loop_end is None:
            if position <= self.loop_start:
                self.set_loop(position, self.loop_start)
            else:
                self.set_loop(self.loop_start, position)
        else:
            self.clear_loop()

    def mark_loop_start(self) -> None:
        position = self.clock.now()
        end = self.loop_end if self.loop_end is not None and self.loop_end > position else None
        self.set_loop(position, end)

    def mark_loop_end(self) -> None:
        position = self.clock.now()
        start = self.loop_start if self.loop_start is not None and self.loop_start < position else 0.0
        self.set_loop(start, position)

    def clear_loop(self) -> None:
        self.stop_practice()
        self.set_loop(None, None)

    def play_loop(self, start: float, end: float) -> None:
        self.set_loop(start, end)
        self.seek(start)
        self._run(QT_TRANSLATE_NOOP("Player", "Could not play: {error}"), lambda: setattr(self.player, "pause", False))

    def start_practice(self, session: PracticeSession) -> bool:
        """Starts the progressive practice over the current loop; returns False if there is no loop."""
        if not self.has_loop():
            return False
        self.set_coupled(False)
        self.practice = session
        self.set_speed_percent(session.speed_percent)
        self.seek(self.loop_start)
        self._run(QT_TRANSLATE_NOOP("Player", "Could not play: {error}"), lambda: setattr(self.player, "pause", False))
        self.practice_changed.emit()
        return True

    def stop_practice(self) -> None:
        if self.practice is not None:
            self.practice = None
            self.practice_changed.emit()

    def _count_loop_repetition(self, position: float) -> None:
        if self.practice is None or not self.has_loop() or not self.clock.is_playing:
            return
        bounds = LoopBounds(self.loop_start, self.loop_end)
        if not has_loop_wrapped(self._previous_time, position, bounds):
            return
        if self.practice.complete_repetition():
            if self.practice.is_finished:
                self.pause()
                self.practice_changed.emit()
                return
            self.set_speed_percent(self.practice.speed_percent)
        self.practice_changed.emit()

    def _audio_track_ids(self) -> tuple[int | None, int | None]:
        """Id of the original audio track and of the added one (the transcription), if they exist."""
        original = transcription = None
        for track in self.player.track_list:
            if track.get("type") != "audio":
                continue
            if track.get("external"):
                transcription = track["id"]
            elif original is None:
                original = track["id"]
        return original, transcription

    def attach_transcription(self, wav: Path) -> None:
        """Adds the rendered WAV as an extra track (it follows speed, loops and seeks) and leaves it available."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            _, previous = self._audio_track_ids()
            if previous is not None:
                self.player.command("audio-remove", str(previous))
            self.player.command("audio-add", str(wav), "select", "Transcription")
        self._run(QT_TRANSLATE_NOOP("Player", "Could not add the transcription: {error}"), apply)
        self.transcription_path = wav
        self._refresh_mixer_sources()
        self.apply_listening_mode()

    def set_listening_mode(self, mode: ListeningMode) -> None:
        """Every track plays its recording or its MIDI. A work without separated tracks has no per-track source: the
        mode is global."""
        if self.mix_track_ids():
            is_midi = mode == ListeningMode.TRANSCRIPTION
            self.set_all_track_sources(TrackSource.MIDI if is_midi else TrackSource.ORIGINAL)
            return
        self.listening_mode = mode
        self.apply_listening_mode()

    def reset_listening_mode(self) -> None:
        """A work opens listening to its original audio; the sources of its tracks come with its mixer state."""
        self.listening_mode = DEFAULT_LISTENING_MODE
        self.apply_listening_mode()

    def apply_listening_mode(self) -> None:
        self._send_mixer_gains()
        if self.is_live_piano_ready():
            self._apply_live_listening()
            return
        if self.live_piano is not None:
            self.live_piano.set_active(False)

        def apply() -> None:
            original, transcription = self._audio_track_ids()
            mode = self.listening_mode
            if transcription is None or original is None or self.mix_track_ids():
                mode = ListeningMode.ORIGINAL
            self.player.lavfi_complex = ""
            if transcription is not None and original is not None:
                self.player.aid = transcription if mode == ListeningMode.TRANSCRIPTION else original

        self._run(QT_TRANSLATE_NOOP("Player", "Could not change what you hear: {error}"), apply)
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def _apply_live_listening(self) -> None:
        """With the live piano, mpv only gives the original audio (or the silence that drives the clock): the piano
        plays the MIDI at the chosen speed, without stretching anything."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            original, _ = self._audio_track_ids()
            if original is not None:
                self.player.aid = original

        self._run(QT_TRANSLATE_NOOP("Player", "Could not change what you hear: {error}"), apply)
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def listening_gains(self) -> tuple[float, float]:
        """Current gain of the mpv audio (or of the mix) and of the live piano (0 if it is not ready). With separated
        tracks the mix carries everything (each track its MIDI audio, or its recording until that is ready) and the
        live piano, which plays the notes of the whole work, is silent."""
        if not self.is_live_piano_ready() or self.mix_track_ids():
            return 1.0, 0.0
        return listening_gains(self.listening_mode, self.has_recording)

    def _apply_levels(self) -> None:
        self._send_live_voice_levels()
        original_gain, live_gain = self.listening_gains()
        volume = mpv_volume(self.volume_percent, original_gain)
        self._run(QT_TRANSLATE_NOOP("Player", "Could not change the volume: {error}"),
                  lambda: setattr(self.player, "volume", volume))
        is_mute = self.is_muted
        if self._is_mix_loaded:
            self.track_mixer.send("master", 0.0 if is_mute else mix_amplitude(self.volume_percent, original_gain))
        if self.live_piano is None or not self.live_piano.is_ready():
            return
        self.live_piano.set_gain(0.0 if is_mute else live_piano_amplitude(self.volume_percent, live_gain))
        self.live_piano.set_active(live_gain > 0.0)

    def set_volume(self, percent: int) -> None:
        self.volume_percent = max(0, min(100, int(percent)))
        self._apply_levels()

    def set_muted(self, is_muted: bool) -> None:
        self.is_muted = is_muted
        self._apply_mute()

    def _apply_mute(self) -> None:
        """mpv is muted by the user's mute, and while the mix sounds."""
        is_mute = self.is_muted or self.is_mix_sounding
        self._run(QT_TRANSLATE_NOOP("Player", "Could not mute: {error}"), lambda: setattr(self.player, "mute", is_mute))
        self._apply_levels()

    def shutdown(self) -> None:
        if self.is_terminated:
            return
        self.close_mix()
        self.is_terminated = True
        self.track_mixer.shutdown()
        if self.live_piano is not None:
            self.live_piano.shutdown()
        if self.live_voices is not None:
            self.live_voices.shutdown()
        try:
            self._forget_mpv_observers()
            self.player.terminate()
        except (mpv.ShutdownError, SystemError) as error:
            logger.error("mpv: closing failed: %s", error)


