"""Reproductor: libmpv embebido con la API de render en un widget QRhi (OpenGL), y su controlador."""
from __future__ import annotations

import ctypes
import locale
import logging
import time
from dataclasses import replace
from enum import Enum
from pathlib import Path

import mpv
from PySide6.QtCore import QCoreApplication, QObject, QT_TRANSLATE_NOOP, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QOpenGLContext

from zapada.app.clock import PlaybackClock
from zapada.app.error_messages import error_text
from zapada.app.gpu import QuadBatch, QuadRenderer, RhiCanvas
from zapada.app.jobs import JobQueue, JobStatus
from zapada.app.live_piano import LivePiano
from zapada.app.track_mixer import TrackMixer
from zapada.errors import CodedError, ErrorInfo
from zapada.live_piano import LIVE_OUTPUT_GAIN
from zapada.app.pitch_speed import (
    HIGH_QUALITY_RESAMPLER, STRETCH_FILTER, AudioSettings, apply_audio_settings, coupled_speed_percent, plan_audio,
)
from zapada.app.practice import LoopBounds, PracticeSession, has_loop_wrapped
from zapada.mix_pipeline import pitch_scale
from zapada.curated_tracks import CuratedTracks, read_curated_tracks, record_curation_decision
from zapada.mix_proxy import STAGE_ID as MIX_PROXY_STAGE, build_arguments, mix_source_paths, proxy_key
from zapada.mix_state import (
    GUIDE_SLIDER, MAX_GUIDE_PERCENT, MAX_PAN_PERCENT, MIN_GUIDE_PERCENT, NO_CURATION, MixHistory, MixPreset, MixState, PartMode,
    apply_preset, is_original_mix, line_fallback_gains, load_mix_state, meter_gains, part_gains, part_pans, part_term,
    save_mix_state,
    source_gains, pan_slider, source_pans, volume_slider, VOLUME_DECIMALS,
)
from zapada.section_split import line_files, section_lines_of
from zapada.stems import OTHERS_STEM, StemsManifest, present_children, read_manifest_or_none
from zapada.track_notes import read_tracks_manifest
from zapada.work import WorkPaths, legacy_mix_proxies, mix_proxies, mix_proxy_path

logger = logging.getLogger(__name__)

MIN_SPEED_PERCENT = 25
MAX_SPEED_PERCENT = 150
SPEED_STEP_PERCENT = 5
DEFAULT_SPEED_PERCENT = 100
DEFAULT_TRANSPOSE_SEMITONES = 0
DEFAULT_VOLUME_PERCENT = 100
DEFAULT_MIX_BALANCE = 0.5
MAX_TRANSPOSE_SEMITONES = 12
SILENT_SAMPLE_RATE = 8000
BACK_CACHE_BYTES = "1GiB"
GL_GET_INTEGER = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
FORWARD_CACHE_BYTES = "512MiB"
# Al volver de la mezcla al original, mpv vuelve a poner Rubber Band en su cadena con el audio callado este tiempo: el
# chasquido de meter el filtro a media señal (medido, ver docs/app.md) no se oye y la mezcla se apaga con su fundido.
ORIGINAL_SWITCH_SECONDS = 0.15
# Un salto con la mezcla sonando la deja callada hasta que mpv muestra el cuadro nuevo (playback-restart), así video
# y audio arrancan juntos; si mpv no avisa en este tiempo, la mezcla sigue igual.
SEEK_HOLD_LIMIT_SECONDS = 1.0
# Desfase entre el video (mpv) y la mezcla por encima del cual mpv salta a donde suena la mezcla, a lo sumo una vez
# por SYNC_CORRECTION_INTERVAL_SECONDS.
VIDEO_SYNC_TOLERANCE_SECONDS = 0.08
SYNC_CORRECTION_INTERVAL_SECONDS = 1.0
MIX_SAVE_DELAY_MILLISECONDS = 300
# Reinicios del proceso del mezclador que se aceptan en la ventana antes de rendirse y avisar.
MIX_RESTART_LIMIT = 3
MIX_RESTART_WINDOW_SECONDS = 60.0
# Propiedades de mpv que observa el controlador, con el nombre del método que las recibe. Van por nombre y no como
# métodos guardados: un método guardado en el controlador lo mencionaría a él mismo (un ciclo de referencias).
MPV_PROPERTY_OBSERVERS = (
    ("time-pos", "_observe_time"),
    ("pause", "_observe_pause"),
    ("duration", "_observe_duration"),
    ("ab-loop-a", "_observe_loop"),
    ("ab-loop-b", "_observe_loop"),
)


class ListeningMode(Enum):
    ORIGINAL = "original"
    TRANSCRIPTION = "midi"
    BOTH = "both"


DEFAULT_LISTENING_MODE = ListeningMode.ORIGINAL

LISTENING_LABELS = {
    ListeningMode.ORIGINAL: QT_TRANSLATE_NOOP("Listening", "Original"),
    ListeningMode.TRANSCRIPTION: QT_TRANSLATE_NOOP("Listening", "MIDI"),
    ListeningMode.BOTH: QT_TRANSLATE_NOOP("Listening", "Both"),
}


def listening_label(mode: ListeningMode) -> str:
    return QCoreApplication.translate("Listening", LISTENING_LABELS[mode])


def is_headless() -> bool:
    """Con la plataforma offscreen no hay contexto GL: mpv corre sin video (vo=null)."""
    return QGuiApplication.platformName() in ("offscreen", "minimal")


def build_mpv_options(headless: bool) -> dict:
    """Opciones de mpv: sin config ni scripts del usuario (uosc), la app dibuja sus controles."""
    options = {
        "config": False,
        "load_scripts": False,
        "input_default_bindings": False,
        "input_vo_keyboard": False,
        "osc": False,
        "osd_level": 0,
        "ytdl": False,
        "idle": "yes",
        "keep_open": "yes",
        "pause": True,
        "hr_seek": "yes",
        "hr_seek_framedrop": False,
        "hwdec": "no",
        "audio_display": "no",
        "sid": "no",
        "cache": "yes",
        "demuxer_max_bytes": FORWARD_CACHE_BYTES,
        "demuxer_max_back_bytes": BACK_CACHE_BYTES,
        "audio_pitch_correction": True,
        # La app arranca en el modo independiente: el estiramiento Rubber Band R3 ya está en la cadena (cambiarlo
        # con la obra sonando da un chasquido; ver `apply_audio_settings`).
        "af": STRETCH_FILTER,
        # El remuestreo de alta calidad sirve al modo acoplado (la velocidad arrastra la altura).
        "audio_swresample_o": HIGH_QUALITY_RESAMPLER,
        # Con la API de render sin bloquear, mpv no debe adelantar los cuadros esperando el vsync.
        "video_timing_offset": 0,
        # Sin decodificación por hardware no hacen falta sus puentes con OpenGL; probarlos al crear el contexto
        # de render costaba unos 180 ms de interfaz congelada al abrir.
        "gpu_hwdec_interop": "no",
        "vo": "null" if headless else "libmpv",
        "log_handler": log_mpv_message,
        "loglevel": "warn",
    }
    if headless:
        options["ao"] = "null"
    return options


def raise_mpv_error(error_code: int, _function, *arguments) -> None:
    """Chequeo de errores de las funciones de libmpv, con las mismas excepciones que python-mpv pero sin su ciclo:
    `ErrorCode.raise_for_ec` guarda la excepción en una variable local antes de lanzarla, y la excepción, su
    traceback y ese cuadro quedan en un ciclo que retiene a toda la pila que llamó (cuadros terminados con sus
    variables locales, `self` incluido) hasta que pase el recolector. python-mpv falla así varias veces al crear
    cada `MPV` (sus atributos de Python pasan primero por una propiedad de mpv que no existe) y cada vez que se lee
    una propiedad no disponible: la vista de obra que creó el reproductor quedaba viva después de borrarla."""
    if error_code < 0:
        raise mpv.ErrorCode.exception_for_ec(error_code, *arguments)


def install_cycle_free_mpv_errors() -> None:
    """Reemplaza el chequeo de errores de python-mpv por `raise_mpv_error` en las funciones de libmpv que lo usan
    (idempotente). python-mpv 1.0.8, la última versión, sigue con el ciclo."""
    for function in vars(mpv.backend).values():
        if getattr(function, "errcheck", None) is mpv.ec_errcheck:
            function.errcheck = raise_mpv_error


def create_mpv(headless: bool) -> mpv.MPV:
    """Crea el mpv de la app; libmpv exige el locale numérico C o termina el proceso."""
    locale.setlocale(locale.LC_NUMERIC, "C")
    install_cycle_free_mpv_errors()
    return mpv.MPV(**build_mpv_options(headless))


def log_mpv_message(level: str, prefix: str, text: str) -> None:
    if level in ("fatal", "error"):
        logger.error("mpv %s: %s", prefix, text.strip())
    else:
        logger.warning("mpv %s: %s", prefix, text.strip())


def clamp_speed_percent(percent: int) -> int:
    return max(MIN_SPEED_PERCENT, min(MAX_SPEED_PERCENT, percent))


def mix_gains(balance: float) -> tuple[float, float]:
    """Ganancias del original y de la transcripción en "Both": balance va de 0 (solo original) a 1 (solo
    transcripción); el centro deja ambos a volumen pleno."""
    original_gain = 1.0 if balance <= 0.5 else 2.0 * (1.0 - balance)
    transcription_gain = 1.0 if balance >= 0.5 else 2.0 * balance
    return original_gain, transcription_gain


def listening_gains(mode: ListeningMode, balance: float, has_recording: bool) -> tuple[float, float]:
    """Ganancia del audio de mpv y del piano en vivo según qué se escucha. Una obra sin grabación (partitura o
    MIDI) no tiene otro sonido que sus notas: con el piano en vivo suena solo él, en cualquier modo."""
    if not has_recording or mode == ListeningMode.TRANSCRIPTION:
        return 0.0, 1.0
    if mode == ListeningMode.BOTH:
        return mix_gains(balance)
    return 1.0, 0.0


def mpv_volume(volume_percent: int, gain: float) -> float:
    """El volumen de mpv es cúbico (la amplitud es (volumen/100)^3): la ganancia se aplica con su raíz cúbica."""
    return volume_percent * gain ** (1.0 / 3.0)


def live_piano_amplitude(volume_percent: int, gain: float) -> float:
    """La misma curva cúbica que mpv, para que el control de volumen mueva igual a los dos."""
    return (volume_percent / 100.0) ** 3 * gain * LIVE_OUTPUT_GAIN


def mix_amplitude(volume_percent: int, gain: float) -> float:
    """Volumen de la mezcla de pistas con la curva cúbica de mpv: suena igual de fuerte que el original."""
    return (volume_percent / 100.0) ** 3 * gain


def silent_source_url(duration: float) -> str:
    """Fuente de silencio de mpv para una obra sin audio: mpv sigue llevando el reloj (velocidad, saltos, loops)."""
    return f"av://lavfi:anullsrc=r={SILENT_SAMPLE_RATE}:cl=mono:d={duration:.3f}"


def build_mix_filter(original_id: int, transcription_id: int, balance: float) -> str:
    """Filtro lavfi-complex que mezcla el audio original y la transcripción (el WAV renderizado, cuando el piano en
    vivo no está disponible)."""
    original_gain, transcription_gain = mix_gains(balance)
    return (
        f"[aid{original_id}]volume={original_gain:.3f}[original];"
        f"[aid{transcription_id}]volume={transcription_gain:.3f}[transcription];"
        "[original][transcription]amix=inputs=2:duration=longest:normalize=0[ao]"
    )


class PlayerController(QObject):
    """Envuelve una instancia de mpv: transporte, velocidad, transposición, loop A-B y práctica."""

    position_changed = Signal(float)
    pause_changed = Signal(bool)
    speed_changed = Signal(int)
    transpose_changed = Signal(int)
    coupling_changed = Signal(bool)
    duration_changed = Signal(float)
    loop_changed = Signal(object, object)
    file_loaded = Signal()
    practice_changed = Signal()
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
    _command_failed = Signal(str, str)

    def __init__(self, player: mpv.MPV, parent: QObject | None = None, track_mixer: TrackMixer | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.clock = PlaybackClock()
        self.speed_percent = DEFAULT_SPEED_PERCENT
        # La velocidad propia del usuario: vale en el modo independiente y se recupera al desacoplar.
        self.independent_speed_percent = DEFAULT_SPEED_PERCENT
        self.is_coupled = False
        self.transpose_semitones = DEFAULT_TRANSPOSE_SEMITONES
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
        # Audio MIDI de cada parte (zapada.part_audio): el que hay y el que ya tiene el proceso del mezclador.
        self._part_renders: dict[str, Path] = {}
        self._sent_part_renders: dict[str, Path] = {}
        self._mix_restarts: list[float] = []
        self.is_mix_sounding = False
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
        self.track_mixer.position_reported.connect(self._on_mix_position)
        self._restart_observed.connect(self._release_mix_hold)
        self._time_observed.connect(self._on_time_observed)
        self._pause_observed.connect(self._on_pause_observed)
        self._duration_observed.connect(self._on_duration_observed)
        self._loop_observed.connect(self._on_loop_observed)
        self._file_loaded_event.connect(self.file_loaded)
        self._command_failed.connect(self._report_failure)
        for name, method_name in MPV_PROPERTY_OBSERVERS:
            player.observe_property(name, getattr(self, method_name))
        player.register_event_callback(self._observe_event)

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
        for name, method_name in MPV_PROPERTY_OBSERVERS:
            self.player.unobserve_property(name, getattr(self, method_name))
        self.player.unregister_event_callback(self._observe_event)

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
        def on_reply(error: Exception | None, _result: object) -> None:
            if error is not None:
                self._command_failed.emit(description, str(error))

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
        self._run(QT_TRANSLATE_NOOP("Player", "pause"), lambda: setattr(self.player, "pause", self.clock.is_playing))

    def pause(self) -> None:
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
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.transpose_semitones)
        self.speed_percent = (coupled_speed_percent(self.transpose_semitones) if self.is_coupled
                              else self.independent_speed_percent)
        self.clock.set_speed(settings.speed)
        self._apply_mpv_audio()
        if self._is_mix_loaded:
            self.track_mixer.send("audio", self.independent_speed_percent / 100, self.transpose_semitones,
                                  self.is_coupled)
            self._invalidate_stale_proxy()
        self.speed_changed.emit(self.speed_percent)

    def _apply_mpv_audio(self) -> None:
        """Lo que estira mpv. Con la mezcla sonando, nada: el único R3 es el del mezclador y mpv solo remuestrea su
        audio callado a la velocidad (lleva el reloj del video)."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.transpose_semitones)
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

    def attach_job_queue(self, queue: JobQueue) -> None:
        """La cola donde corre el render del proxy de Optimizar."""
        self._job_queue = queue
        queue.job_finished.connect(self._on_job_finished)

    def open_mix(self, paths: WorkPaths, work_id: str) -> None:
        """Al abrir una obra: lee sus pistas separadas y el estado guardado del mezclador, y carga las pistas en el
        proceso del mezclador. Sin pistas, el mezclador no tiene nada y suena siempre el original."""
        self.close_mix()
        self._mix_paths, self._work_id = paths, work_id
        self._mix_history.clear()
        try:
            self._mix_state = load_mix_state(paths)
        except CodedError as error:
            logger.error("No se pudo leer el estado del mezclador de %s: %s", paths.root, error.info)
            self._report_error(error.info)
            self._mix_state = MixState()
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        stems = [] if manifest is None else [stem for stem in manifest.stems if (paths.stems_dir / stem.file).is_file()]
        self._stem_names = tuple(stem.name for stem in stems)
        self._read_curation()
        self.mix_state_changed.emit(self._mix_state.copy())
        if not stems:
            return
        self._manifest_stamp = paths.stems_manifest_file.stat().st_mtime_ns
        self._send_mix_load(manifest)

    def _send_mix_load(self, manifest: StemsManifest) -> None:
        """Manda al mezclador las pistas de la obra abierta con la mezcla y la velocidad de ahora."""
        self._sent_part_renders = dict(self._part_renders)
        self.track_mixer.send("load", self._mixer_sources(manifest), manifest.sample_rate, self._mixer_gains(),
                              (self.independent_speed_percent / 100, self.transpose_semitones, self.is_coupled),
                              self._mixer_meter_gains(), self._mixer_pans())

    def _mixer_sources(self, manifest: StemsManifest) -> dict[str, str]:
        """Los archivos del mezclador: las pistas separadas y curadas y el audio MIDI de cada parte."""
        sources = mix_source_paths(self._mix_paths, manifest, self._curated, self._line_files)
        sources.update({part_term(track): str(path) for track, path in self._sent_part_renders.items()})
        return sources

    def _send_mixer_sources(self) -> None:
        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file)
        if manifest is None:
            return
        self._sent_part_renders = dict(self._part_renders)
        self.track_mixer.send("sources", self._mixer_sources(manifest), self._mixer_gains(),
                              self._mixer_meter_gains(), self._mixer_pans())

    def attach_part_renders(self, renders: dict[str, Path]) -> None:
        """El audio MIDI de cada parte con el sonido de su ficha (zapada.part_audio, pista a archivo): en MIDI y en
        Ambos suena en el mezclador con el M, S, volumen y paneo de su carril. Un diccionario vacío lo quita."""
        renders = {track: Path(path) for track, path in renders.items() if track in self.mix_track_ids()}
        if renders == self._part_renders:
            return
        self._part_renders = renders
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._apply_levels()
        self._update_mix_engine()
        self.listening_changed.emit()

    def part_render_tracks(self) -> tuple[str, ...]:
        """Las pistas cuyo audio MIDI tiene el mezclador."""
        return tuple(self._part_renders)

    def is_part_midi_wanted(self) -> bool:
        """Lo que se escucha incluye el MIDI y hay audio MIDI de las partes: lo toca el mezclador, pista por pista."""
        return bool(self._part_renders) and self.has_recording and self.listening_mode != ListeningMode.ORIGINAL

    def _send_mixer_gains(self) -> None:
        if not self._is_mix_loaded:
            return
        self.track_mixer.send("gains", self._mixer_gains(), self._mixer_meter_gains(), self._mixer_pans())
        self._invalidate_stale_proxy()

    def _read_curation(self) -> None:
        """Lee la curación de Otros de la obra abierta (si tiene) y olvida el estado de las unidades que ya no existen.
        Un curation.json ilegible se avisa y el mezclador sigue con las pistas de stems.json."""
        self._curated, self._curated_mix = None, NO_CURATION
        if OTHERS_STEM in self._stem_names:
            try:
                self._curated = read_curated_tracks(self._mix_paths.curation_file)
            except CodedError as error:
                logger.error("No se pudo leer la curación de %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
        if self._curated is not None:
            self._curated_mix = self._curated.mix()
        self._read_section_lines()
        present = set(self.mix_track_ids())
        self._mix_state.tracks = {name: settings for name, settings in self._mix_state.tracks.items()
                                  if name in present}
        if self._mix_state.your_part.track not in (None, *present):
            self._mix_state.your_part.track = None
            self._mix_state.your_part.instrument = None

    def _read_section_lines(self) -> None:
        """Las líneas de cada sección de tracks.json (Coro 1, Trompeta 2) cuya sección está en el mezclador. Un
        tracks.json ilegible se avisa y el mezclador sigue sin líneas."""
        lines, dirty, files = {}, frozenset(), {}
        if self._mix_paths is not None and self._stem_names:
            try:
                manifest = read_tracks_manifest(self._mix_paths)
            except CodedError as error:
                logger.error("No se pudieron leer las líneas de %s: %s", self._mix_paths.root, error.info)
                self._report_error(error.info)
            else:
                lines, dirty = section_lines_of(manifest)
                files = line_files(manifest)
        present = {*self._stem_names, *self._curated_mix.parents}
        lines = {line: section for line, section in lines.items()
                 if section in present and (self._mix_paths.root / files[line]).is_file()}
        self._line_files = {line: files[line] for line in lines}
        self._curated_mix = replace(self._curated_mix, lines=lines, dirty_lines=dirty & lines.keys())

    def section_lines(self) -> dict[str, str]:
        """Las líneas de las secciones de la obra abierta, cada una con su sección."""
        return dict(self._curated_mix.lines)

    def reload_mix_if_stems_changed(self) -> None:
        """Tras una separación nueva (o rehecha) de la obra abierta, vuelve a cargar las pistas; tras partir una
        sección en líneas (o volver a 1), suma o saca sus líneas."""
        paths = self._mix_paths
        if paths is None or not paths.stems_manifest_file.is_file():
            return
        if paths.stems_manifest_file.stat().st_mtime_ns != self._manifest_stamp:
            self.open_mix(paths, self._work_id)
            return
        before = (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files)
        self._read_section_lines()
        if (self._curated_mix.lines, self._curated_mix.dirty_lines, self._line_files) == before:
            return
        present = set(self.mix_track_ids())
        self._mix_state.tracks = {name: settings for name, settings in self._mix_state.tracks.items()
                                  if name in present}
        if self._mix_state.your_part.track not in (None, *present):
            self._mix_state.your_part.track = None
            self._mix_state.your_part.instrument = None
        if self._is_mix_loaded:
            self._send_mixer_sources()
            self._invalidate_stale_proxy()
        self._apply_levels()
        self._update_mix_engine()
        self.mix_state_changed.emit(self._mix_state.copy())

    def close_mix(self) -> None:
        """Al cerrar la obra: guarda lo pendiente, vuelve al original y descarga las pistas."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_mix_state()
        if self.is_mix_sounding:
            self._stop_mix()
        if self._switch_timer.isActive():
            self._switch_timer.stop()
            self._finish_switch_to_original()
        self._cancel_optimize_job()
        if self._is_mix_loaded:
            self.track_mixer.send("unload")
        self._is_mix_loaded = False
        self._active_proxy = None
        self._part_renders, self._sent_part_renders = {}, {}
        self._mix_paths, self._work_id, self._stem_names = None, "", ()
        self._curated, self._curated_mix = None, NO_CURATION
        self._mix_state = MixState()
        self._mix_history.clear()

    def is_mix_loaded(self) -> bool:
        """El proceso del mezclador ya tiene las pistas de la obra abierta (puede sonar la mezcla)."""
        return self._is_mix_loaded

    def track_names(self) -> tuple[str, ...]:
        """Las pistas separadas de la obra abierta, en el orden del manifiesto."""
        return self._stem_names

    def mix_track_ids(self) -> tuple[str, ...]:
        """Las pistas del mezclador: las separadas, las unidades curadas de Otros y las líneas de cada sección."""
        return (*self._stem_names, *self._curated_mix.parents, *self._curated_mix.lines)

    def curated_tracks(self) -> CuratedTracks | None:
        """La curación de Otros de la obra abierta, con las decisiones del usuario; None si no tiene."""
        return self._curated

    def mix_state(self) -> MixState:
        return self._mix_state.copy()

    def is_original_active(self) -> bool:
        """Suena el audio original: no hay pistas separadas o el estado del mezclador deja todo como en la grabación
        (TRK-05). No depende de qué se escucha (Original, MIDI o Ambos)."""
        return is_original_mix(self._mix_state, self._stem_names, self._curated_mix)

    def set_track_gain(self, track_id: str, gain: float) -> None:
        """Volumen de una pista, de 0 a 1."""
        percent = round(max(0.0, min(1.0, gain)) * 100, VOLUME_DECIMALS)
        percent = int(percent) if percent.is_integer() else percent
        self._change_track(track_id, lambda settings: replace(settings, volume_percent=percent),
                           slider=volume_slider(track_id))

    def set_track_pan(self, track_id: str, pan: float) -> None:
        """Panorama de una pista, de -1 (izquierda) a 1 (derecha); 0 es el centro."""
        percent = round(max(-1.0, min(1.0, pan)) * MAX_PAN_PERCENT)
        self._change_track(track_id, lambda settings: replace(settings, pan_percent=percent),
                           slider=pan_slider(track_id))

    def set_track_muted(self, track_id: str, is_muted: bool) -> None:
        self._change_track(track_id, lambda settings: replace(settings, is_muted=is_muted))

    def set_track_solo(self, track_id: str, is_solo: bool) -> None:
        self._change_track(track_id, lambda settings: replace(settings, is_soloed=is_solo))

    def apply_preset(self, preset: MixPreset) -> None:
        self._change_mix(apply_preset(self._mix_state, preset))

    def set_play_along(self, is_enabled: bool) -> None:
        """El switch Yo toco."""
        state = self._mix_state.copy()
        state.is_your_part_enabled = is_enabled
        self._change_mix(state)

    def set_my_part(self, track_id: str | None, instrument: str | None = None) -> None:
        """La parte de Yo toco. `instrument` es el instrumento del catálogo elegido cuando no es la pista misma (un
        saxo que suena dentro de `other`); no cambia el sonido, se guarda para nombrar la parte."""
        if track_id is not None:
            self._check_track(track_id)
        state = self._mix_state.copy()
        state.your_part.track = track_id
        state.your_part.instrument = instrument if track_id is not None else None
        self._change_mix(state)

    def set_part_mode(self, mode: PartMode) -> None:
        state = self._mix_state.copy()
        state.your_part.mode = mode
        self._change_mix(state)

    def set_guide_level(self, level: float) -> None:
        """Nivel de la guía, de 0,05 a 0,5 (5 a 50 %)."""
        state = self._mix_state.copy()
        state.your_part.guide_percent = max(MIN_GUIDE_PERCENT, min(MAX_GUIDE_PERCENT, round(level * 100)))
        self._change_mix(state, slider=GUIDE_SLIDER)

    def set_expanded_tracks(self, track_ids: list[str]) -> None:
        """Las familias expandidas en la lista de pistas (se guardan por obra, no cambian el sonido)."""
        state = self._mix_state.copy()
        state.expanded = list(track_ids)
        self._change_mix(state)

    def record_curation(self, key: str, action: str, choice: str | None = None, instrument: str | None = None) -> None:
        """Lo que el usuario decide sobre la curación de Otros (MEGA-10, MEGA-11, MEGA-14): recuperar, sacar, plegar,
        devolver, contestar o confirmar. Se guarda en curation.json y la mezcla sigue sonando con las pistas nuevas."""
        if self._mix_paths is None or self._curated is None:
            raise ValueError("La obra abierta no tiene curación de Otros")
        try:
            record_curation_decision(self._mix_paths.curation_file, key, action, choice, instrument)
        except CodedError as error:
            logger.error("No se pudo guardar la decisión %s sobre %s: %s", action, key, error.info)
            self._report_error(error.info)
            return
        previous_sources = self._curated.source_files()
        previous_state = self._mix_state.copy()
        self._read_curation()
        changed, self._mix_state = self._mix_state, previous_state
        if self._is_mix_loaded and self._curated is not None and self._curated.source_files() != previous_sources:
            manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file)
            self.track_mixer.send("sources", self._mixer_sources(manifest), self._mixer_gains(changed),
                                  self._mixer_meter_gains(changed), self._mixer_pans(changed))
        self.curation_changed.emit()
        if changed == self._mix_state:
            if self._is_mix_loaded:
                self._invalidate_stale_proxy()
            self.mix_state_changed.emit(changed.copy())
            return
        self._change_mix(changed, is_user_edit=False)

    def _check_track(self, track_id: str) -> None:
        if track_id not in self.mix_track_ids():
            raise ValueError(f"La obra no tiene la pista {track_id!r}")

    def _change_track(self, track_id: str, change, slider: str = "") -> None:
        self._check_track(track_id)
        state = self._mix_state.copy()
        settings = change(state.settings(track_id))
        if settings.is_default():
            state.tracks.pop(track_id, None)
        else:
            state.tracks[track_id] = settings
        self._change_mix(state, slider=slider)

    def can_undo_mix(self) -> bool:
        return self._mix_history.can_undo()

    def can_redo_mix(self) -> bool:
        return self._mix_history.can_redo()

    def undo_mix(self) -> bool:
        """Deshace el último cambio del mezclador (M, S, volúmenes, atajos, Yo toco). False sin nada que deshacer."""
        return self._restore_mix(self._mix_history.undo(self._mix_state))

    def redo_mix(self) -> bool:
        return self._restore_mix(self._mix_history.redo(self._mix_state))

    def _restore_mix(self, state: MixState | None) -> bool:
        """Vuelve a un estado de la historia. Las pistas que la obra ya no tiene (una unidad curada que el usuario sacó
        después) se olvidan, y la parte de Yo toco también si era una de ellas."""
        if state is None:
            return False
        present = set(self.mix_track_ids())
        state.tracks = {name: settings for name, settings in state.tracks.items() if name in present}
        if state.your_part.track not in (None, *present):
            state.your_part.track, state.your_part.instrument = None, None
        self._change_mix(state, is_user_edit=False)
        return True

    def _change_mix(self, state: MixState, is_user_edit: bool = True, slider: str = "") -> None:
        """Aplica un estado nuevo del mezclador. Un cambio del usuario (no un deshacer ni lo que arrastra una decisión
        de la curación) queda en la historia de deshacer; los de un mismo `slider` seguidos, en un solo paso."""
        if state == self._mix_state:
            return
        if is_user_edit and self._mix_history.record(self._mix_state, state, slider):
            self.mix_edited.emit()
        self._mix_state = state
        if self._mix_paths is not None:
            self._save_timer.start()
        self._send_mixer_gains()
        self._update_mix_engine()
        self.mix_state_changed.emit(state.copy())

    def _source_gains(self) -> dict[str, float]:
        return source_gains(self._mix_state, self._stem_names, self._curated_mix)

    def _source_pans(self) -> dict[str, float]:
        return source_pans(self._mix_state, self._stem_names, self._curated_mix)

    def current_source_pans(self) -> dict[str, float]:
        """El panorama de cada archivo de la mezcla de hoy (de -1 a 1; lo usan Optimizar y la exportación de video)."""
        return self._source_pans()

    def current_source_gains(self) -> dict[str, float]:
        """Las ganancias de cada archivo de la mezcla de hoy (las que usa Optimizar y la exportación de video)."""
        return self._source_gains()

    def current_meter_gains(self) -> dict[str, float]:
        """Con qué ganancia se oye cada unidad curada de la mezcla de hoy."""
        return self._meter_gains()

    def _meter_gains(self) -> dict[str, float]:
        return meter_gains(self._mix_state, self._stem_names, self._curated_mix)

    def _listening_shares(self) -> tuple[float, float]:
        """Cuánto suenan las pistas grabadas y el audio MIDI de las partes en el mezclador."""
        if not self.is_part_midi_wanted():
            return 1.0, 0.0
        return listening_gains(self.listening_mode, self.mix_balance, self.has_recording)

    def _mixer_gains(self, state: MixState | None = None) -> dict[str, float]:
        """Lo que manda el mezclador: las pistas grabadas con su parte de lo que se escucha y, en MIDI o Ambos, el
        audio MIDI de cada parte con el M, S y volumen de su carril."""
        state = self._mix_state if state is None else state
        recorded_share, midi_share = self._listening_shares()
        gains = {name: gain * recorded_share
                 for name, gain in source_gains(state, self._stem_names, self._curated_mix).items()}
        for track, gain in part_gains(state, self._stem_names, self._sent_part_renders, self._curated_mix).items():
            gains[part_term(track)] = gain * midi_share
        # Yo toco en una línea que no es limpia: las hermanas suenan en MIDI en lugar de la grabación de la sección.
        for track, gain in line_fallback_gains(state, self._stem_names, self._curated_mix).items():
            if track in self._sent_part_renders:
                gains[part_term(track)] = gains.get(part_term(track), 0.0) + gain * recorded_share
        return gains

    def needs_line_fallback(self) -> bool:
        """Yo toco eligió una línea que no es limpia: las hermanas necesitan su audio MIDI."""
        return bool(line_fallback_gains(self._mix_state, self._stem_names, self._curated_mix))

    def _mixer_meter_gains(self, state: MixState | None = None) -> dict[str, float]:
        state = self._mix_state if state is None else state
        recorded_share = self._listening_shares()[0]
        return {name: gain * recorded_share
                for name, gain in meter_gains(state, self._stem_names, self._curated_mix).items()}

    def _mixer_pans(self, state: MixState | None = None) -> dict[str, float]:
        state = self._mix_state if state is None else state
        pans = source_pans(state, self._stem_names, self._curated_mix)
        for track, pan in part_pans(state, self._stem_names, self._sent_part_renders, self._curated_mix).items():
            pans[part_term(track)] = pan
        return pans

    def _save_mix_state(self) -> None:
        if self._mix_paths is None:
            return
        try:
            save_mix_state(self._mix_paths, self._mix_state)
        except (CodedError, OSError) as error:
            info = ErrorInfo.from_exception(error)
            logger.error("No se pudo guardar el estado del mezclador de %s: %s", self._mix_paths.root, info)
            self._report_error(info)

    def _report_error(self, info: ErrorInfo) -> None:
        self.error_occurred.emit(error_text(info))

    def _on_mix_loaded(self, _duration: float) -> None:
        if self._mix_paths is None:
            return
        self._is_mix_loaded = True
        self.track_mixer.send("loop", *self._mix_loop())
        if self._sent_part_renders != self._part_renders:
            self._send_mixer_sources()
        self._apply_levels()
        self._update_mix_engine()

    def _on_mix_failed(self, info: ErrorInfo) -> None:
        """El mezclador no puede sonar (pistas ilegibles, sin dispositivo, proceso caído): vuelve el original."""
        logger.error("Mezclador de pistas no disponible: %s", info)
        if self.is_mix_sounding:
            self._stop_mix()
            self._switch_timer.stop()
            self._finish_switch_to_original()
        self._is_mix_loaded = False
        self._report_error(info)

    def _on_mix_process_ended(self) -> None:
        """El proceso del mezclador murió: se vuelve a levantar con el estado de ahora (ganancias, solo, silencio,
        velocidad, loop y la posición del reloj; el mezclador nuevo retoma al cargar). Mientras tanto suena el original.
        Si ya se reinició MIX_RESTART_LIMIT veces en MIX_RESTART_WINDOW_SECONDS, o no se puede cargar, se avisa en la
        interfaz y sigue el original."""
        if self.is_terminated or self._mix_paths is None:
            return
        now = time.monotonic()
        self._mix_restarts = [moment for moment in self._mix_restarts if now - moment < MIX_RESTART_WINDOW_SECONDS]
        manifest = read_manifest_or_none(self._mix_paths.stems_manifest_file)
        if len(self._mix_restarts) >= MIX_RESTART_LIMIT or manifest is None:
            self._on_mix_failed(ErrorInfo("mix-process-ended"))
            return
        self._mix_restarts.append(now)
        logger.warning("Se reinicia el proceso del mezclador de %s (reinicio %d de %d)", self._mix_paths.root,
                       len(self._mix_restarts), MIX_RESTART_LIMIT)
        self._is_mix_loaded = False
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self.is_mix_sounding = False
        self._is_switching_to_original = False
        self._apply_mute()
        self._apply_mpv_audio()
        self._send_mix_load(manifest)

    def _wants_mix(self) -> bool:
        """Suena la mezcla cuando hay pistas cargadas, el estado no es "todo sonando" y lo que se escucha incluye la
        grabación. Sin el piano en vivo (el MIDI es el WAV que mezcla mpv) la mezcla solo reemplaza al original en
        el modo Original."""
        if not self._is_mix_loaded or not self.has_recording:
            return False
        if self.is_part_midi_wanted():
            return True
        if self.is_original_active():
            return False
        if not self.is_live_piano_ready() and self.listening_mode != ListeningMode.ORIGINAL:
            return False
        return self.listening_gains()[0] > 0.0

    def _update_mix_engine(self) -> None:
        if self.is_terminated:
            return
        is_wanted = self._wants_mix()
        if is_wanted and not self.is_mix_sounding:
            self._start_mix()
        elif not is_wanted and self.is_mix_sounding:
            self._stop_mix()

    def _start_mix(self) -> None:
        """Del original a la mezcla: mpv se calla y deja de estirar, y la mezcla arranca donde está el reloj."""
        self._switch_timer.stop()
        self._is_switching_to_original = False
        self.is_mix_sounding = True
        self._apply_mute()
        self._apply_mpv_audio()
        self.track_mixer.send("seek", self.clock.now(), False)
        self.track_mixer.send("play", self.clock.is_playing)
        self.track_mixer.send("open")

    def _stop_mix(self) -> None:
        """De la mezcla al original: mpv vuelve a poner su estiramiento callado y, pasado ORIGINAL_SWITCH_SECONDS, se
        oye mpv y la mezcla se apaga."""
        self.is_mix_sounding = False
        self._is_switching_to_original = True
        self._is_waiting_for_restart = False
        self._hold_timer.stop()
        self._apply_mute()
        self._apply_mpv_audio()
        self._switch_timer.start()

    def _finish_switch_to_original(self) -> None:
        self._is_switching_to_original = False
        self._apply_mute()
        if not self.is_mix_sounding:
            self.track_mixer.send("play", False)
            self.track_mixer.send("close")
            self._clear_levels()

    def _release_mix_hold(self) -> None:
        self._hold_timer.stop()
        if self._is_waiting_for_restart:
            self._is_waiting_for_restart = False
            self.track_mixer.send("hold", False)

    def _clear_levels(self) -> None:
        """Los vúmetros vuelven a cero (pausa, fin de la mezcla o cambio al audio original)."""
        track_ids = self.mix_track_ids()
        self.track_levels_changed.emit({name: 0.0 for name in track_ids})
        self.track_stereo_levels_changed.emit({name: (0.0, 0.0) for name in track_ids})
        self.master_levels_changed.emit((0.0, 0.0))
        self.levels_cleared.emit()

    def _on_mix_position(self, seconds: float, stamp: float, levels: dict, master: tuple) -> None:
        """Lo que informa el mezclador mientras suena: el reloj sigue a la mezcla, los vúmetros reciben el nivel de cada
        pista y, si el video quedó lejos, mpv salta a donde suena la mezcla."""
        if not self.is_mix_sounding or not self.clock.is_playing or self._is_waiting_for_restart:
            return
        self.clock.observe(seconds, stamp)
        stereo = {name: self._track_level(levels, name) for name in self.mix_track_ids()}
        for parent, children in present_children(self._stem_names).items() if self._sent_part_renders else ():
            stereo[parent] = tuple(max(pair) for pair in zip(stereo[parent], *(stereo[child] for child in children), strict=False))
        self.track_levels_changed.emit({name: max(pair) for name, pair in stereo.items()})
        self.track_stereo_levels_changed.emit(stereo)
        self.master_levels_changed.emit(master)
        self._correct_video_drift(seconds, stamp)

    @staticmethod
    def _track_level(levels: dict, track: str) -> tuple[float, float]:
        """Nivel de un carril: el de su pista grabada y el de su audio MIDI, el mayor de cada canal."""
        recorded = levels.get(track, (0.0, 0.0))
        midi = levels.get(part_term(track), (0.0, 0.0))
        return max(recorded[0], midi[0]), max(recorded[1], midi[1])

    def video_drift(self, mix_seconds: float, stamp: float) -> float | None:
        """Cuánto va el video (mpv) delante (+) o detrás (-) de la mezcla en el instante `stamp`."""
        if self._mpv_time is None:
            return None
        position, observed_at = self._mpv_time
        return position + (stamp - observed_at) * self.clock.speed - mix_seconds

    def _correct_video_drift(self, mix_seconds: float, stamp: float) -> None:
        drift = self.video_drift(mix_seconds, stamp)
        if drift is None or abs(drift) <= VIDEO_SYNC_TOLERANCE_SECONDS:
            return
        if stamp - self._last_sync_correction < SYNC_CORRECTION_INTERVAL_SECONDS:
            return
        self._last_sync_correction = stamp
        self.sync_corrections += 1
        target = mix_seconds + (time.monotonic() - stamp) * self.clock.speed
        logger.info("Video a %.0f ms de la mezcla: mpv salta a %.3f s", drift * 1000, target)
        self._run_async(QT_TRANSLATE_NOOP("Player", "seek"), "seek", str(target), "absolute+exact")

    # Proxy de Optimizar -------------------------------------------------------------------------------------------

    def _proxy_audio(self) -> tuple[float, int, bool]:
        return self.independent_speed_percent / 100, self.transpose_semitones, self.is_coupled

    def current_proxy_key(self) -> str:
        speed, pitch, is_coupled = self._proxy_audio()
        return proxy_key(self._mixer_gains(), speed, pitch, is_coupled, self._manifest_stamp, self._mixer_pans())

    def is_optimized(self) -> bool:
        """Suena el proxy de Optimizar (la mezcla ya renderizada) en lugar de la mezcla en vivo."""
        return self._active_proxy is not None

    def start_optimize(self) -> bool:
        """Renderiza la mezcla actual a un proxy (trabajo de CPU con progreso y cancelación en el panel de trabajos) y
        al terminar la reproduce desde ahí: `optimize_ready`. Si ese proxy ya existe, se usa enseguida. Devuelve False
        si no hay nada que optimizar (sin pistas, sin cola, o suena el original) o si suena el audio MIDI de las partes
        (Optimizar renderiza las pistas grabadas), también el de las líneas hermanas de una línea no limpia."""
        if self._job_queue is None or self._mix_paths is None or not self._is_mix_loaded or self.is_original_active():
            return False
        if self.is_part_midi_wanted() or self.needs_line_fallback():
            return False
        key = self.current_proxy_key()
        if self._active_proxy is not None and self._active_proxy[0] == key:
            return True
        path = mix_proxy_path(self._mix_paths.root, self._work_id, key)
        if path.is_file():
            self._activate_proxy(key, path)
            return True
        if self._optimize_job is not None and self._optimize_key == key:
            return True
        self._cancel_optimize_job()
        speed, pitch, is_coupled = self._proxy_audio()
        arguments = build_arguments(self._mix_paths.root, path, speed, pitch, is_coupled, self._source_gains(),
                              self._source_pans())
        label = QCoreApplication.translate("Player", "Optimize the mix")
        self._optimize_key = key
        self._optimize_job = self._job_queue.enqueue(label, arguments, self._mix_paths.root, MIX_PROXY_STAGE)
        return True

    def _on_job_finished(self, job) -> None:
        if job is not self._optimize_job:
            return
        key, self._optimize_job, self._optimize_key = self._optimize_key, None, None
        if job.status == JobStatus.FAILED:
            self._report_error(job.error)
        path = mix_proxy_path(self._mix_paths.root, self._work_id, key)
        if job.status == JobStatus.DONE and key == self.current_proxy_key() and path.is_file():
            self._activate_proxy(key, path)
        else:
            self.optimize_stopped.emit()

    def _activate_proxy(self, key: str, path: Path) -> None:
        speed, pitch, is_coupled = self._proxy_audio()
        self._active_proxy = (key, path)
        self.track_mixer.send("proxy", str(path), pitch_scale(pitch) if is_coupled else speed)
        for other in (*mix_proxies(self._mix_paths.root, self._work_id), *legacy_mix_proxies(self._work_id)):
            if other != path:
                other.unlink(missing_ok=True)
        self.optimize_ready.emit()

    def _cancel_optimize_job(self) -> None:
        job, self._optimize_job, self._optimize_key = self._optimize_job, None, None
        if job is not None and self._job_queue is not None and job.is_active:
            self._job_queue.cancel(job)

    def _invalidate_stale_proxy(self) -> None:
        """Cualquier cambio de la configuración deja viejo al proxy (o al que se está renderizando): se vuelve a la
        mezcla en vivo y se avisa."""
        key = self.current_proxy_key()
        is_stale_job = self._optimize_job is not None and self._optimize_key != key
        is_stale_proxy = self._active_proxy is not None and self._active_proxy[0] != key
        if not is_stale_job and not is_stale_proxy:
            return
        if is_stale_job:
            self._cancel_optimize_job()
        if is_stale_proxy:
            self._active_proxy = None
            self.track_mixer.send("proxy", None, 1.0)
        self.optimize_invalidated.emit()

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


GL_FRAMEBUFFER_BINDING = 0x8CA6


def resolve_gl_symbol(_context: object, name: bytes) -> int:
    """La dirección de una función de OpenGL en el contexto actual, para mpv. Es una función suelta y no un método:
    el puntero que la envuelve vive en el widget, y un método cerraría un ciclo widget, puntero, método, widget."""
    gl_context = QOpenGLContext.currentContext()
    if gl_context is None:
        return 0
    address = gl_context.getProcAddress(name)
    return int(address) if address else 0


class MpvVideoWidget(RhiCanvas):
    """Superficie de video: un widget QRhi (OpenGL) donde mpv dibuja con su API de render, y encima, en la misma
    pasada, las escenas superpuestas (el teclado sobre el video). Sirve en Wayland, X11 y Windows (WGL).

    mpv dibuja sin bloquear (block_for_target_time desactivado): así la interfaz no queda atada a los cuadros por
    segundo del video y el resto de las visualizaciones se mueve a la frecuencia de la pantalla."""

    frame_requested = Signal()
    clicked = Signal()
    double_clicked = Signal()
    render_ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.is_headless = is_headless()
        self.player = create_mpv(self.is_headless)
        self.overlays: list = []
        self._render_context: mpv.MpvRenderContext | None = None
        self._proc_address_function = mpv.MpvGlGetProcAddressFn(resolve_gl_symbol)
        self._get_integer = None
        self.frame_requested.connect(self.update)
        # 16:9 chico: con la franja de la multipista, el visor dividido y el panel de trabajos la ventana no crece.
        self.setMinimumSize(96, 54)
        self.setMouseTracking(True)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QGuiApplication.styleHints().mouseDoubleClickInterval())
        self._click_timer.timeout.connect(self.clicked)

    def is_ready_for_playback(self) -> bool:
        """mpv solo puede abrir el vo libmpv cuando ya existe el contexto de render."""
        return self.is_headless or self._render_context is not None

    def clear_color(self) -> QColor:
        return QColor(0, 0, 0)

    def initialize(self, command_buffer) -> None:
        super().initialize(command_buffer)
        if self.is_headless or self._render_context is not None:
            return
        self._render_context = mpv.MpvRenderContext(
            self.player, "opengl", opengl_init_params={"get_proc_address": self._proc_address_function}
        )
        self._render_context.update_cb = self.frame_requested.emit
        address = resolve_gl_symbol(None, b"glGetIntegerv")
        self._get_integer = GL_GET_INTEGER(address) if address else None
        if self._get_integer is None:
            logger.error("OpenGL sin glGetIntegerv: el video no se puede dibujar")
        self.render_ready.emit()

    def paint_scene(self, batch: QuadBatch, renderer: QuadRenderer) -> None:
        for overlay in self.overlays:
            if not overlay.isVisible():
                continue
            scene = QuadBatch()
            overlay.paint_scene(scene, renderer)
            place = overlay.geometry()
            scene.translate(place.x() - self.x(), place.y() - self.y())
            batch.extend(scene)

    def render(self, command_buffer) -> None:
        batch = QuadBatch()
        self.paint_scene(batch, self.renderer)
        self.render_batch(command_buffer, batch, before_draw=self._render_video)

    def _render_video(self, command_buffer) -> None:
        """mpv dibuja en el framebuffer de la pasada abierta (el de este widget), fuera del control de QRhi."""
        if self._render_context is None or self._get_integer is None:
            return
        size = self.renderTarget().pixelSize()
        command_buffer.beginExternal()
        framebuffer = ctypes.c_int(0)
        self._get_integer(GL_FRAMEBUFFER_BINDING, ctypes.byref(framebuffer))
        self._render_context.render(
            flip_y=True,
            block_for_target_time=False,
            opengl_fbo={"fbo": framebuffer.value, "w": size.width(), "h": size.height()},
        )
        command_buffer.endExternal()

    def mousePressEvent(self, event) -> None:
        """Un clic pausa; se espera el intervalo de doble clic para no pausar al pasar a pantalla completa."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.start()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self.double_clicked.emit()

    def releaseResources(self) -> None:
        self.release_render_context()
        super().releaseResources()

    def release_render_context(self) -> None:
        """Libera el contexto de render con el contexto GL activo; va antes de terminar mpv."""
        if self._render_context is None:
            return
        rhi = self.rhi()
        if rhi is not None:
            rhi.makeThreadLocalNativeContextCurrent()
        self._render_context.update_cb = None
        self._render_context.free()
        self._render_context = None
