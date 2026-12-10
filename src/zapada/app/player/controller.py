"""Controlador del reproductor sobre mpv: transporte, velocidad y altura, loops y práctica, modos de escucha y volumen.
La mezcla de pistas está en mix_control.py, Optimizar en proxy_optimization.py y el widget de video en mpv_video.py."""
from __future__ import annotations

import logging
import time
import weakref
from pathlib import Path

import mpv
from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, QTimer, Signal

from zapada.app.player.click_control import ClickControlMixin
from zapada.app.player.listening import (
    DEFAULT_LISTENING_MODE,
    ListeningMode,
    build_mix_filter,
    listening_gains,
    live_piano_amplitude,
    mix_amplitude,
    mpv_volume,
)
from zapada.app.player.live_piano import LivePiano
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
from zapada.app.tasks.jobs import JobQueue
from zapada.app.ui.workers import post_to_main_thread
from zapada.audio.click import ClickGrid, ClickSettings
from zapada.audio.mix_state import NO_CURATION, MixHistory, MixState
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.playback_limits import (
    DEFAULT_SPEED_PERCENT,
    DEFAULT_VOLUME_PERCENT,
    MAX_SPEED_PERCENT,
    MIN_SPEED_PERCENT,
    SPEED_STEP_PERCENT,
)
from zapada.audio.takes import Take
from zapada.separation.curated_tracks import CuratedTracks
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

DEFAULT_TRANSPOSE_SEMITONES = 0
DEFAULT_MIX_BALANCE = 0.5
MAX_TRANSPOSE_SEMITONES = 12
SILENT_SAMPLE_RATE = 8000
# Al volver de la mezcla al original, mpv vuelve a poner Rubber Band en su cadena con el audio callado este tiempo: el
# chasquido de meter el filtro a media señal (medido, ver docs/app.md) no se oye y la mezcla se apaga con su fundido.
ORIGINAL_SWITCH_SECONDS = 0.15
# Un salto con la mezcla sonando la deja callada hasta que mpv muestra el cuadro nuevo (playback-restart), así video
# y audio arrancan juntos; si mpv no avisa en este tiempo, la mezcla sigue igual.
SEEK_HOLD_LIMIT_SECONDS = 1.0
MIX_SAVE_DELAY_MILLISECONDS = 300
# Propiedades de mpv que observa el controlador, con el nombre del método que las recibe. Van por nombre y no como
# métodos guardados: un método guardado en el controlador lo mencionaría a él mismo (un ciclo de referencias).
MPV_PROPERTY_OBSERVERS = (
    ("time-pos", "_observe_time"),
    ("pause", "_observe_pause"),
    ("duration", "_observe_duration"),
    ("ab-loop-a", "_observe_loop"),
    ("ab-loop-b", "_observe_loop"),
)


def clamp_speed_percent(percent: int) -> int:
    return max(MIN_SPEED_PERCENT, min(MAX_SPEED_PERCENT, percent))


def silent_source_url(duration: float) -> str:
    """Fuente de silencio de mpv para una obra sin audio: mpv sigue llevando el reloj (velocidad, saltos, loops)."""
    return f"av://lavfi:anullsrc=r={SILENT_SAMPLE_RATE}:cl=mono:d={duration:.3f}"


class PlayerController(ClickControlMixin, MixControlMixin, ProxyOptimizationMixin, QObject):
    """Envuelve una instancia de mpv: transporte, velocidad, transposición, loop A-B y práctica."""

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
    # Mezclador de pistas (API para la interfaz, docs/app.md): el estado nuevo tras cada cambio, el nivel de cada pista
    # de 0 a 1 unas 30 veces por segundo mientras suena la mezcla, y el proxy de Optimizar listo, invalidado o detenido
    # sin proxy (el trabajo falló o se canceló).
    mix_state_changed = Signal(object)
    track_levels_changed = Signal(dict)
    # El nivel por canal de cada pista, {pista: (izquierdo, derecho)}, y el de la salida general (izquierdo, derecho).
    track_stereo_levels_changed = Signal(dict)
    master_levels_changed = Signal(tuple)
    levels_cleared = Signal()
    # Cambió la curación de Otros de la obra abierta (se recuperó, sacó, contestó o confirmó una unidad): las pistas
    # del panel se rearman con `curated_tracks()`.
    curation_changed = Signal()
    # El usuario hizo un cambio nuevo en el mezclador (un paso nuevo para deshacer, TRK-04).
    mix_edited = Signal()
    optimize_ready = Signal()
    optimize_invalidated = Signal()
    optimize_stopped = Signal()

    _time_observed = Signal(float)
    _pause_observed = Signal(bool)
    _duration_observed = Signal(float)
    _loop_observed = Signal()
    _file_loaded_event = Signal()
    _restart_observed = Signal()

    def __init__(self, player: mpv.MPV, parent: QObject | None = None, track_mixer: TrackMixer | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.clock = PlaybackClock()
        self.speed_percent = DEFAULT_SPEED_PERCENT
        # La velocidad propia del usuario: vale en el modo independiente y se recupera al desacoplar.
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
        self.mix_balance = DEFAULT_MIX_BALANCE
        self.volume_percent = DEFAULT_VOLUME_PERCENT
        self.is_muted = False
        self.is_silenced = False
        self.live_piano: LivePiano | None = None
        self.has_recording = True
        self._fixed_duration: float | None = None
        self._previous_time = 0.0
        self.is_terminated = False
        self.track_mixer = track_mixer or TrackMixer(self)
        self._job_queue: JobQueue | None = None
        self._mix_paths: WorkPaths | None = None
        self._work_id = ""
        self._stem_names: tuple[str, ...] = ()
        self._curated: CuratedTracks | None = None
        self._curated_mix = NO_CURATION
        self._line_files: dict[str, str] = {}
        self._manifest_stamp = 0
        self._mix_state = MixState()
        self._mix_history = MixHistory()
        self._is_mix_loaded = False
        # Audio MIDI de cada parte (zapada.audio.part_audio): el que hay y el que ya tiene el proceso del mezclador.
        self._part_renders: dict[str, Path] = {}
        self._sent_part_renders: dict[str, Path] = {}
        # Tomas grabadas sobre la obra (zapada.audio.takes): las de takes.json y su archivo por nombre en el mezclador.
        self._takes: list[Take] = []
        self._take_files: dict[str, Path] = {}
        self._mix_restarts: list[float] = []
        self.is_mix_sounding = False
        self._click_settings = ClickSettings()
        self._click_grid: ClickGrid | None = None
        self._is_counting_in = False
        self._is_mix_started_by_count_in = False
        self._is_switching_to_original = False
        self._is_waiting_for_restart = False
        self._mpv_time: tuple[float, float] | None = None
        self._last_sync_correction = 0.0
        self.sync_corrections = 0
        self._optimize_job = None
        self._optimize_key: str | None = None
        self._active_proxy: tuple[str, Path] | None = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(MIX_SAVE_DELAY_MILLISECONDS)
        self._save_timer.timeout.connect(self._save_mix_state)
        self._switch_timer = QTimer(self)
        self._switch_timer.setSingleShot(True)
        self._switch_timer.setInterval(round(ORIGINAL_SWITCH_SECONDS * 1000))
        self._switch_timer.timeout.connect(self._finish_switch_to_original)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(round(SEEK_HOLD_LIMIT_SECONDS * 1000))
        self._hold_timer.timeout.connect(self._release_mix_hold)
        self.track_mixer.loaded.connect(self._on_mix_loaded)
        self.track_mixer.failed.connect(self._on_mix_failed)
        self.track_mixer.ended.connect(self._on_mix_process_ended)
        self.track_mixer.counted_in.connect(self._on_counted_in)
        self.track_mixer.position_reported.connect(self._on_mix_position)
        self._restart_observed.connect(self._release_mix_hold)
        self._time_observed.connect(self._on_time_observed)
        self._pause_observed.connect(self._on_pause_observed)
        self._duration_observed.connect(self._on_duration_observed)
        self._loop_observed.connect(self._on_loop_observed)
        self._file_loaded_event.connect(self.file_loaded)
        self._mpv_property_callbacks = [(name, self._bridge_to_main_thread(method_name))
                                        for name, method_name in MPV_PROPERTY_OBSERVERS]
        self._mpv_event_callback = self._bridge_to_main_thread("_observe_event")
        for name, callback in self._mpv_property_callbacks:
            player.observe_property(name, callback)
        player.register_event_callback(self._mpv_event_callback)

    def _bridge_to_main_thread(self, method_name: str):
        """Función que mpv llama desde su hilo de eventos: pasa la llamada al hilo de la interfaz sin guardar al
        controlador (soltar en el hilo de mpv la última referencia a un objeto de Qt rompe el registro de Shiboken)."""
        method_ref = weakref.WeakMethod(getattr(self, method_name))

        def callback(*arguments: object) -> None:
            post_to_main_thread(method_ref, *arguments)

        return callback

    def _observe_time(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._time_observed.emit(float(value))

    def _observe_pause(self, _name: str, value: bool | None) -> None:
        if value is not None:
            self._pause_observed.emit(bool(value))

    def _observe_duration(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._duration_observed.emit(float(value))

    def _observe_loop(self, _name: str, _value: float | str | None) -> None:
        self._loop_observed.emit()

    def _observe_event(self, event: mpv.MpvEvent) -> None:
        event_id = event.event_id.value
        if event_id == mpv.MpvEventID.FILE_LOADED:
            self._file_loaded_event.emit()
        elif event_id == mpv.MpvEventID.PLAYBACK_RESTART:
            self._restart_observed.emit()

    def _forget_mpv_observers(self) -> None:
        """mpv guarda los métodos que lo observan y el controlador guarda a mpv: soltarlos al cerrar corta ese ciclo,
        y el controlador se libera en el acto, en el hilo principal (no cuando pase el recolector de basura)."""
        for name, callback in self._mpv_property_callbacks:
            self.player.unobserve_property(name, callback)
        self.player.unregister_event_callback(self._mpv_event_callback)

    def _on_time_observed(self, position: float) -> None:
        self._mpv_time = (position, time.monotonic())
        # Con la mezcla sonando el reloj sigue al motor de audio (_on_mix_position); en pausa sigue a mpv (cuadro a
        # cuadro, saltos).
        if not self.is_mix_sounding or not self.clock.is_playing:
            self.clock.observe(position)
        self._count_loop_repetition(position)
        self._previous_time = position
        self.position_changed.emit(position)

    def _on_pause_observed(self, is_paused: bool) -> None:
        self.clock.set_playing(not is_paused)
        if self.is_mix_sounding:
            if is_paused:
                self.track_mixer.send("play", False)
                self._clear_levels()
            elif self._is_mix_started_by_count_in:
                self._is_mix_started_by_count_in = False
            else:
                # La mezcla arranca donde quedó el reloj en la pausa (mpv lo llevó, cuadro a cuadro incluido).
                self.track_mixer.send("seek", self.clock.now(), False)
                self.track_mixer.send("play", True)
        self.pause_changed.emit(is_paused)

    def _on_duration_observed(self, duration: float) -> None:
        if self._fixed_duration is not None:
            return
        self.clock.duration = duration
        self.duration_changed.emit(duration)

    def _on_loop_observed(self) -> None:
        self.loop_start = self._read_loop_point("ab-loop-a")
        self.loop_end = self._read_loop_point("ab-loop-b")
        if self.practice is not None and not self.has_loop():
            self.stop_practice()
        if self.live_piano is not None:
            self.live_piano.set_loop((self.loop_start, self.loop_end) if self.has_loop() else None)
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

    def _run(self, description: str, action) -> None:
        """Ejecuta una orden de mpv; una falla se informa a la interfaz y queda en el log."""
        if self.is_terminated:
            return
        try:
            action()
        except (mpv.ShutdownError, SystemError, TypeError, ValueError) as error:
            self._report_failure(description, str(error))

    def _run_async(self, description: str, *command: str) -> None:
        """Orden de mpv sin esperar su respuesta: un salto mientras mpv carga o decodifica tardaba hasta 100 ms
        en volver y congelaba la interfaz. La falla llega desde el hilo de eventos de mpv por una señal."""
        report_ref = weakref.WeakMethod(self._report_failure)

        def on_reply(error: Exception | None, _result: object) -> None:
            if error is not None:
                post_to_main_thread(report_ref, description, str(error))

        self._run(description, lambda: self.player.command_async(*command, callback=on_reply))

    def _report_failure(self, description: str, error: str) -> None:
        logger.error("mpv: falló %s: %s", description, error)
        message = QCoreApplication.translate("Player", "Could not {action}: {error}")
        self.error_occurred.emit(message.format(action=QCoreApplication.translate("Player", description),
                                                error=error))

    def load(self, video: Path) -> None:
        self._fixed_duration = None
        self._run(QT_TRANSLATE_NOOP("Player", "load the video"), lambda: self.player.loadfile(str(video)))

    def load_silence(self, duration: float) -> None:
        """Una obra sin audio con el piano en vivo: mpv reproduce silencio de esa duración para llevar el reloj.
        La duración que informa mpv de esa fuente es una estimación, así que vale la de la obra."""
        self._fixed_duration = duration
        self.clock.duration = duration
        self._run(QT_TRANSLATE_NOOP("Player", "load the video"),
                  lambda: self.player.loadfile(silent_source_url(duration)))
        self.duration_changed.emit(duration)

    def attach_live_piano(self, live_piano: LivePiano) -> None:
        """El piano en vivo reemplaza al WAV renderizado apenas está listo; si falla, sigue el WAV."""
        self.live_piano = live_piano
        live_piano.ready.connect(self.apply_listening_mode)
        live_piano.failed.connect(lambda _info: self.apply_listening_mode())
        live_piano.set_transpose(self.transpose_semitones)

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
        self._run(QT_TRANSLATE_NOOP("Player", "pause"), lambda: setattr(self.player, "pause", self.clock.is_playing))

    def pause(self) -> None:
        self._cancel_count_in()
        self._run(QT_TRANSLATE_NOOP("Player", "pause"), lambda: setattr(self.player, "pause", True))

    def resume(self) -> None:
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))

    def seek(self, seconds: float) -> None:
        """Posición absoluta y exacta (hr-seek); el reloj salta enseguida para que la interfaz no espere a mpv."""
        target = max(0.0, min(seconds, self.clock.duration or seconds))
        self.clock.jump(target)
        self._previous_time = target
        if self.is_mix_sounding:
            # Sonando, la mezcla espera callada en el destino a que mpv muestre el cuadro nuevo.
            self._is_waiting_for_restart = self.clock.is_playing
            self.track_mixer.send("seek", target, self._is_waiting_for_restart)
            if self._is_waiting_for_restart:
                self._hold_timer.start()
        self._run_async(QT_TRANSLATE_NOOP("Player", "seek"), "seek", str(target), "absolute+exact")
        self.position_changed.emit(target)

    def seek_relative(self, delta_seconds: float) -> None:
        self.seek(self.clock.now() + delta_seconds)

    def step_frame(self, direction: int) -> None:
        command = "frame-step" if direction > 0 else "frame-back-step"
        self._run_async(QT_TRANSLATE_NOOP("Player", "step a frame"), command)

    def set_speed_percent(self, percent: int) -> None:
        """Velocidad propia (modo independiente). Acoplada, la velocidad sigue a la transposición: se recuerda el
        valor para cuando se desacople, pero no se aplica."""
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
        self.transpose_changed.emit(self.transpose_semitones)

    @property
    def pitch_shift_semitones(self) -> float:
        """La altura que se le pide al audio: los semitonos enteros más la afinación fina (cents y La). Los visores
        usan solo `transpose_semitones`."""
        return self.transpose_semitones + fine_tuning_semitones(self.fine_cents, self.reference_hz)

    def set_fine_tuning(self, cents: int, reference_hz: int) -> None:
        """Afinación fina (COMP-03): cents de -50 a +50 y La de referencia de 415 a 466 Hz. Solo mueve el audio."""
        self.fine_cents = clamp_fine_cents(cents)
        self.reference_hz = clamp_reference_hz(reference_hz)
        self._apply_audio()
        self.tuning_changed.emit(self.fine_cents, self.reference_hz)

    def set_coupled(self, is_coupled: bool) -> None:
        """Acopla (o desacopla) altura y tempo. El cambio no mueve la posición: solo cambian velocidad y altura."""
        if is_coupled == self.is_coupled:
            return
        if is_coupled:
            self.stop_practice()
        self.is_coupled = is_coupled
        self._apply_audio()
        self.coupling_changed.emit(is_coupled)

    def _apply_audio(self) -> None:
        """Velocidad y altura que corresponden al modo vigente, en mpv, en el reloj visual y en la interfaz."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.pitch_shift_semitones)
        self.speed_percent = (coupled_speed_percent(self.pitch_shift_semitones) if self.is_coupled
                              else self.independent_speed_percent)
        self.clock.set_speed(settings.speed)
        self._apply_mpv_audio()
        if self._is_mix_loaded:
            self.track_mixer.send("audio", self.independent_speed_percent / 100, self.pitch_shift_semitones,
                                  self.is_coupled)
            self._invalidate_stale_proxy()
        self.speed_changed.emit(self.speed_percent)

    def _apply_mpv_audio(self) -> None:
        """Lo que estira mpv. Con la mezcla sonando, nada: el único R3 es el del mezclador y mpv solo remuestrea su
        audio callado a la velocidad (lleva el reloj del video)."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.pitch_shift_semitones)
        if self.is_mix_sounding:
            settings = AudioSettings(speed=settings.speed, pitch_ratio=1.0, is_pitch_corrected=False)
        self._run(QT_TRANSLATE_NOOP("Player", "change the speed"), lambda: apply_audio_settings(self.player, settings))

    def set_loop(self, start: float | None, end: float | None) -> None:
        def apply() -> None:
            self.player.ab_loop_a = "no" if start is None else start
            self.player.ab_loop_b = "no" if end is None else end

        self._run(QT_TRANSLATE_NOOP("Player", "set the loop"), apply)

    def cycle_loop_point(self) -> None:
        """L: la primera vez marca A, la segunda marca B y la tercera borra el loop."""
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
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))

    def start_practice(self, session: PracticeSession) -> bool:
        """Empieza la práctica progresiva sobre el loop actual; devuelve False si no hay loop."""
        if not self.has_loop():
            return False
        self.set_coupled(False)
        self.practice = session
        self.set_speed_percent(session.speed_percent)
        self.seek(self.loop_start)
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))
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
        """Id de la pista de audio original y de la agregada (la transcripción), si existen."""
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
        """Agrega el WAV renderizado como pista extra (sigue velocidad, loops y seeks) y lo deja disponible."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            _, previous = self._audio_track_ids()
            if previous is not None:
                self.player.command("audio-remove", str(previous))
            self.player.command("audio-add", str(wav), "select", "Transcripción")
        self._run(QT_TRANSLATE_NOOP("Player", "add the transcription"), apply)
        self.transcription_path = wav
        self.apply_listening_mode()

    def set_listening_mode(self, mode: ListeningMode) -> None:
        self.listening_mode = mode
        self.apply_listening_mode()

    def set_mix_balance(self, balance: float) -> None:
        self.mix_balance = max(0.0, min(1.0, balance))
        if self.is_part_midi_wanted():
            self._send_mixer_gains()
            self._update_mix_engine()
        elif self.is_live_piano_ready():
            self._apply_levels()
            self._update_mix_engine()
        elif self.listening_mode == ListeningMode.BOTH:
            self.apply_listening_mode()

    def apply_listening_mode(self) -> None:
        if self._sent_part_renders:
            self._send_mixer_gains()
        if self.is_live_piano_ready():
            self._apply_live_listening()
            return
        if self.live_piano is not None:
            self.live_piano.set_active(False)

        def apply() -> None:
            original, transcription = self._audio_track_ids()
            mode = self.listening_mode
            if transcription is None or original is None:
                mode = ListeningMode.ORIGINAL
            if mode == ListeningMode.BOTH:
                self.player.lavfi_complex = build_mix_filter(original, transcription, self.mix_balance)
                return
            self.player.lavfi_complex = ""
            if transcription is not None and original is not None:
                self.player.aid = transcription if mode == ListeningMode.TRANSCRIPTION else original

        self._run(QT_TRANSLATE_NOOP("Player", "change what you hear"), apply)
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def _apply_live_listening(self) -> None:
        """Con el piano en vivo mpv solo da el audio original (o el silencio que lleva el reloj): el MIDI lo toca
        el piano a la velocidad elegida, sin estirar nada."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            original, _ = self._audio_track_ids()
            if original is not None:
                self.player.aid = original

        self._run(QT_TRANSLATE_NOOP("Player", "change what you hear"), apply)
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def listening_gains(self) -> tuple[float, float]:
        """Ganancia vigente del audio de mpv (o de la mezcla) y del piano en vivo (0 si no está listo). Con el audio
        MIDI de las partes en el mezclador, la mezcla lleva todo y el piano en vivo calla."""
        if not self.is_live_piano_ready() or self.is_part_midi_wanted():
            return 1.0, 0.0
        return listening_gains(self.listening_mode, self.mix_balance, self.has_recording)

    def _apply_levels(self) -> None:
        original_gain, live_gain = self.listening_gains()
        volume = mpv_volume(self.volume_percent, original_gain)
        self._run(QT_TRANSLATE_NOOP("Player", "change the volume"), lambda: setattr(self.player, "volume", volume))
        is_mute = self.is_muted or self.is_silenced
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

    def set_silenced(self, is_silenced: bool) -> None:
        """El modo de espera calla la grabación sin tocar el silencio que eligió el usuario."""
        self.is_silenced = is_silenced
        self._apply_mute()

    def _apply_mute(self) -> None:
        """mpv calla con el silencio del usuario, el del modo de espera, y mientras suena la mezcla (o se pasa de ella al
        original)."""
        is_mute = self.is_muted or self.is_silenced or self.is_mix_sounding or self._is_switching_to_original
        self._run(QT_TRANSLATE_NOOP("Player", "mute"), lambda: setattr(self.player, "mute", is_mute))
        self._apply_levels()

    # Mezclador de pistas ------------------------------------------------------------------------------------------

    # Proxy de Optimizar -------------------------------------------------------------------------------------------

    def shutdown(self) -> None:
        if self.is_terminated:
            return
        self.close_mix()
        self.is_terminated = True
        self.track_mixer.shutdown()
        if self.live_piano is not None:
            self.live_piano.shutdown()
        try:
            self._forget_mpv_observers()
            self.player.terminate()
        except (mpv.ShutdownError, SystemError) as error:
            logger.error("mpv: falló al cerrar: %s", error)


